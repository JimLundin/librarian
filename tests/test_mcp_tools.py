import asyncio
import io
import json
from typing import Final
lazy from pathlib import Path

import pytest
from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.edges import EdgeKind
from librarian.core.leases import Mode
from librarian.core.writes import ALLOWED, BLOCKED
from librarian.shell.interfaces import hook
from librarian.shell.interfaces.mcp import (
    CLAIM,
    DEPENDENCIES,
    DEPENDENTS,
    IMPACT,
    MY_LEASES,
    NO_AGENT,
    NOTICES,
    PREVIEW,
    RELEASE,
    RENEW,
    SUGGEST_READS,
    SYMBOLS,
    WHO_OWNS,
    ClaimItem,
    MissingAgentError,
    Tools,
    build_server,
)
from tests.support import (
    BILLING,
    librarian_at,
    make_repo,
    requests,
    stage,
    symbol,
)

TOTAL: Final = "billing.py::total"
VAT: Final = "billing.py::Invoice.vat"
REPORT: Final = "caller.py::report"
AMOUNT: Final = "billing.py::Invoice.amount"
TOPLEVEL: Final = "caller.py::<toplevel>"
DESCRIPTIONS: Final = FrozenOrderedDict({
    "claim": CLAIM,
    "renew": RENEW,
    "release": RELEASE,
    "who_owns": WHO_OWNS,
    "my_leases": MY_LEASES,
    "notices": NOTICES,
    "symbols": SYMBOLS,
    "dependents": DEPENDENTS,
    "dependencies": DEPENDENCIES,
    "suggest_reads": SUGGEST_READS,
    "impact": IMPACT,
    "preview": PREVIEW,
})


def _tools(repo: Path, agent: str | None = "a") -> Tools:
    return Tools(librarian_at(make_repo(repo)), agent)


def _items(mode: Mode, *symbols: str) -> FrozenList[ClaimItem]:
    return FrozenList(ClaimItem(symbol, mode) for symbol in symbols)


def test_server_names_itself_and_describes_every_tool(repo: Path) -> None:
    server = build_server(librarian_at(make_repo(repo)), "a")
    listed = asyncio.run(server.list_tools())
    assert server.name == "librarian"
    assert {tool.name: tool.description for tool in listed} == dict(
        DESCRIPTIONS
    )


def test_tools_without_an_agent_refuse(repo: Path) -> None:
    with pytest.raises(MissingAgentError, match=NO_AGENT):
        _ = _tools(repo, None).renew()


def test_explicit_agent_overrides_the_default(repo: Path) -> None:
    tools = _tools(repo)
    tests = (
        "tests/test_billing.py::helper",
        "tests/test_billing.py::test_amount",
    )
    assert tools.claim(_items(Mode.BODY, REPORT, *tests)).get("ok")
    match claimed := tools.claim(_items(Mode.BODY, TOTAL, VAT), agent="b"):
        case {"granted": [{"agent": "b"}, {"agent": "b"}]}:
            pass
        case _:
            pytest.fail(f"b was not granted both: {claimed}")
    assert [lease.get("intent") for lease in tools.who_owns(TOTAL)] == [""]
    assert not tools.suggest_reads([REPORT], agent="b")
    assert tools.renew(agent="b") == {"renewed": 2}
    assert tools.release([TOTAL], agent="b") == {"released": 1}
    assert [lease.get("symbol") for lease in tools.my_leases(agent="b")] == [
        VAT
    ]


def test_notices_are_read_for_the_named_agent(repo: Path) -> None:
    found = librarian_at(make_repo(repo))
    _ = found.claim("b", requests(Mode.BODY, symbol(AMOUNT)), "")
    _ = (repo / "billing.py").write_text(
        BILLING.replace("def total(items):", "def total(items, discount=0):"),
        encoding="utf-8",
    )
    stage(repo, "billing.py")
    assert found.gate("a", notify=True).allowed
    (notice,) = Tools(found, "a").notices(agent="b")
    assert f"changed the signature of {TOTAL}" in notice


def test_edge_kinds_filter_the_graph(repo: Path) -> None:
    tools = _tools(repo)
    assert list(tools.dependents(TOTAL, [EdgeKind.IMPORT])) == [
        {"src": TOPLEVEL, "dst": TOTAL, "kind": "import", "exact": True}
    ]
    assert tools.dependencies(TOPLEVEL)
    assert not tools.dependencies(TOPLEVEL, [EdgeKind.CALL])


def test_impact_honours_depth_and_lists_the_affected(repo: Path) -> None:
    impact = _tools(repo).impact([TOTAL], 1)
    assert list(impact.get("affected", ())) == [
        {"symbol": AMOUNT, "hops": 1},
        {"symbol": REPORT, "hops": 1},
    ]
    assert not impact.get("tests")


def test_preview_lists_the_changed_symbols(repo: Path) -> None:
    tools = _tools(repo)
    _ = (repo / "billing.py").write_text(
        BILLING.replace("sum(i.price", "math.fsum(i.price"), encoding="utf-8"
    )
    assert list(tools.preview(str(repo / "billing.py"))) == [
        f"body      {TOTAL}"
    ]


def test_hook_judges_relative_paths_from_the_working_directory(
    repo: Path,
) -> None:
    def payload() -> io.StringIO:
        return io.StringIO(
            json.dumps({
                "tool_name": "Write",
                "tool_input": {"file_path": "billing.py", "content": "x = 1\n"},
            })
        )

    def here() -> Path:
        return repo

    first = hook.run(payload(), io.StringIO(), {"LIBRARIAN_AGENT": "a"}, here)
    second = hook.run(payload(), io.StringIO(), {"LIBRARIAN_AGENT": "b"}, here)
    assert (first, second) == (ALLOWED, BLOCKED)


def test_hook_allows_writes_outside_a_checkout(tmp_path: Path) -> None:
    err = io.StringIO()
    payload = io.StringIO(
        json.dumps({
            "cwd": str(tmp_path),
            "tool_name": "Write",
            "tool_input": {"file_path": "x.py", "content": ""},
        })
    )
    assert hook.run(payload, err, {"LIBRARIAN_AGENT": "a"}) == ALLOWED
    assert not err.getvalue()

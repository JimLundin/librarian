import asyncio
import io
import json
from typing import Final
lazy from pathlib import Path

import pytest
from ordered.types import FrozenList, FrozenOrderedDict

from librarian.core.edges import EdgeKind
from librarian.core.holds import AgentName, Aspect
from librarian.core.writes import ALLOWED, BLOCKED
from librarian.shell.interfaces import hook
from librarian.shell.interfaces.mcp import (
    CLAIM,
    DEPENDENCIES,
    DEPENDENTS,
    IMPACT,
    MY_HOLDS,
    NO_AGENT,
    NOTICES,
    PREVIEW,
    RELEASE,
    RENEW,
    SYMBOLS,
    WHO_OWNS,
    MissingAgentError,
    Tools,
    WriteItem,
    build_server,
)
from tests.support import (
    BILLING,
    claim,
    commit,
    librarian_at,
    make_repo,
    stage,
    symbol,
)

TOTAL: Final = "billing.py::total"
VAT: Final = "billing.py::Invoice.vat"
REPORT: Final = "caller.py::report"
AMOUNT: Final = "billing.py::Invoice.amount"
TOPLEVEL: Final = "caller.py::<toplevel>"
INVOICE: Final = "billing.py::Invoice"
DESCRIPTIONS: Final = FrozenOrderedDict({
    "claim": CLAIM,
    "renew": RENEW,
    "release": RELEASE,
    "who_owns": WHO_OWNS,
    "my_holds": MY_HOLDS,
    "notices": NOTICES,
    "symbols": SYMBOLS,
    "dependents": DEPENDENTS,
    "dependencies": DEPENDENCIES,
    "impact": IMPACT,
    "preview": PREVIEW,
})


def _tools(repo: Path, agent: str | None = "a") -> Tools:
    return Tools(librarian_at(make_repo(repo)), agent)


def _writes(aspect: Aspect, *symbols: str) -> FrozenList[WriteItem]:
    return FrozenList(WriteItem(symbol, aspect) for symbol in symbols)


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
    assert tools.claim(_writes(Aspect.BODY, REPORT, *tests)).get("ok")
    match claimed := tools.claim(_writes(Aspect.BODY, TOTAL, VAT), agent="b"):
        case {"granted": [{"agent": "b", "writes": [_, _]}]}:
            pass
        case _:
            pytest.fail(f"b was not granted both: {claimed}")
    assert [held.get("agent") for held in tools.who_owns(TOTAL)] == ["a", "b"]
    assert tools.renew(agent="b") == {"renewed": 1}
    assert tools.release([TOTAL], agent="b") == {"released": 1}
    assert [held.get("writes") for held in tools.my_holds(agent="b")] == [
        FrozenList(({"symbol": VAT, "aspect": "body"},))
    ]


def test_bodies_of_a_caller_and_its_callee_do_not_conflict(repo: Path) -> None:
    tools = _tools(repo)
    assert tools.claim(_writes(Aspect.BODY, REPORT)).get("ok")
    assert tools.claim(_writes(Aspect.BODY, TOTAL), agent="b").get("ok")


def test_two_body_writes_conflict(repo: Path) -> None:
    tools = _tools(repo)
    assert tools.claim(_writes(Aspect.BODY, TOTAL), intent="fsum").get("ok")
    assert tools.claim(_writes(Aspect.BODY, TOTAL), agent="b") == {
        "ok": False,
        "granted": FrozenList(),
        "conflicts": FrozenList((
            f"{TOTAL}: you write its body, a writes its body (intent: 'fsum')",
        )),
        "error": None,
        "tests": FrozenList(),
    }


def test_members_clash_with_a_signature_but_not_a_body(repo: Path) -> None:
    tools = _tools(repo)
    assert tools.claim(_writes(Aspect.BODY, INVOICE)).get("ok")
    assert tools.claim(_writes(Aspect.MEMBERS, INVOICE), agent="b").get("ok")
    match tools.claim(_writes(Aspect.SIGNATURE, INVOICE), agent="c"):
        case {"conflicts": [body, members]}:
            assert (
                f"{INVOICE}: you write its signature, a writes its body" == body
            )
            assert (
                f"{INVOICE}: you write its signature, b writes its members"
                == (members)
            )
        case refused:
            pytest.fail(f"unexpected result: {refused}")


def test_a_signature_change_conflicts_with_a_hold_that_uses_it(
    repo: Path,
) -> None:
    tools = _tools(repo)
    assert tools.claim(_writes(Aspect.BODY, REPORT)).get("ok")
    assert tools.claim(_writes(Aspect.SIGNATURE, TOTAL), agent="b").get(
        "conflicts"
    ) == FrozenList((f"{TOTAL}: you change its signature, which a reads",))
    assert tools.claim(_writes(Aspect.BODY, AMOUNT), agent="c").get("ok")
    assert tools.claim(_writes(Aspect.BODY, REPORT), agent="d").get(
        "conflicts"
    ) == FrozenList((f"{REPORT}: you write its body, a writes its body",))


def test_widened_reads_conflict_with_signature_writes(repo: Path) -> None:
    tools = _tools(repo)
    assert tools.claim(reads=[VAT]).get("ok")
    assert tools.claim(_writes(Aspect.SIGNATURE, VAT), agent="b").get(
        "conflicts"
    ) == FrozenList((f"{VAT}: you change its signature, which a reads",))
    assert tools.claim(_writes(Aspect.SIGNATURE, TOTAL), agent="b").get("ok")
    assert tools.claim(_writes(Aspect.BODY, VAT, AMOUNT)).get(
        "conflicts"
    ) == FrozenList((f"{TOTAL}: b changes its signature, which you read",))


def test_an_aspect_the_kind_lacks_is_refused(repo: Path) -> None:
    tools = _tools(repo)
    assert tools.claim(_writes(Aspect.MEMBERS, TOTAL)) == {
        "ok": False,
        "granted": FrozenList(),
        "conflicts": FrozenList(),
        "error": f"{TOTAL} is a function and has no members to write",
        "tests": FrozenList(),
    }
    assert tools.claim(_writes(Aspect.SIGNATURE, TOPLEVEL)).get("error") == (
        f"{TOPLEVEL} is a toplevel and has no signature to write"
    )
    assert tools.my_holds() == FrozenList()


def test_unknown_symbols_are_refused(repo: Path) -> None:
    missing = "billing.py::missing"
    tools = _tools(repo)
    refused = tools.claim(_writes(Aspect.BODY, missing))
    assert refused.get("error") == (
        f"{missing} is not a symbol; to add it, claim the members of its scope"
    )
    assert tools.claim(reads=[missing]).get("error")


def test_notices_are_read_for_the_named_agent(repo: Path) -> None:
    found = librarian_at(make_repo(repo))
    commit(repo, "callers")
    assert claim(found, "b", Aspect.BODY, symbol(AMOUNT)).ok
    _ = (repo / "billing.py").write_text(
        BILLING.replace("def total(items):", "def total(items, discount=0):"),
        encoding="utf-8",
    )
    stage(repo, "billing.py")
    commit(repo, "discount")
    (notice,) = Tools(found, "a").notices(agent="b")
    assert notice.startswith("HEAD moved to ")
    assert not found.notices(AgentName("b"))


def test_edge_kinds_filter_the_graph(repo: Path) -> None:
    tools = _tools(repo)
    assert tools.dependencies(REPORT, [EdgeKind.CALL]) == FrozenList((
        {"src": REPORT, "dst": TOTAL, "kind": "call", "exact": True},
    ))
    assert tools.dependents(TOTAL)
    assert not tools.dependents(TOTAL, [EdgeKind.TYPE])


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

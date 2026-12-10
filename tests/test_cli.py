from typing import Final
lazy from pathlib import Path

import pytest
from ordered.types import FrozenOrderedDict

from librarian.core.codemap import page, summary
from librarian.core.leases import AGENT_ENV, Mode
from librarian.core.writes import report
from librarian.shell.application import INDEXER_ENV
from librarian.shell.interfaces.cli import (
    COMMAND,
    NO_AGENT,
    NOT_A_REPOSITORY,
    OK,
    REFUSED,
    GateCommand,
    HookCommand,
    MapCommand,
    McpCommand,
    build_parser,
    main,
)
from tests.support import BILLING, librarian_at, requests, stage, symbol

P: Final = "billing.py"
TOTAL: Final = symbol("billing.py::total")
AMOUNT: Final = symbol("billing.py::Invoice.amount")
BODY_EDIT: Final = BILLING.replace("sum(i.price", "math.fsum(i.price")
SIG_EDIT: Final = BILLING.replace(
    "def total(items):", "def total(items, discount=0):"
)
QUIET: Final = FrozenOrderedDict({INDEXER_ENV: ""})
AS_A: Final = FrozenOrderedDict({INDEXER_ENV: "", AGENT_ENV: "a"})


def _help(capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    with pytest.raises(SystemExit) as stopped:
        _ = main(argv, QUIET)
    assert stopped.value.code == 0
    return " ".join(capsys.readouterr().out.split())


def _read(*argv: str) -> object:
    return COMMAND.validate_python(vars(build_parser().parse_args(argv)))


def _staged(repo: Path, source: str) -> None:
    _ = (repo / P).write_text(source, encoding="utf-8")
    stage(repo, P)


def _says(text: str, *phrases: str) -> bool:
    return all(f" {phrase} " in f" {text} " for phrase in phrases)


def test_help_names_every_command(capsys: pytest.CaptureFixture[str]) -> None:
    text = _help(capsys, "--help")
    assert text.startswith("usage: librarian ")
    assert _says(
        text,
        "Symbol-level leases for parallel coding agents.",
        "path inside the repository (default: cwd)",
        "run the MCP server over stdio",
        "Claude Code PreToolUse hook (reads JSON on stdin)",
        "pre-commit check of staged changes",
        "write an HTML map of the codebase to stdout for CI",
    )


def test_map_help_names_its_options(capsys: pytest.CaptureFixture[str]) -> None:
    assert _says(
        _help(capsys, "map", "--help"),
        "mark the symbols changed since this revision",
        "write a Markdown summary instead of the HTML",
    )


def test_parser_reads_every_command() -> None:
    assert _read("mcp") == McpCommand("mcp", ".")
    assert _read("hook") == HookCommand("hook", ".")
    assert _read("--repo", "r", "gate") == GateCommand(
        "gate", "r", None, no_notify=False
    )
    assert _read("gate", "--agent", "a", "--no-notify") == GateCommand(
        "gate", ".", "a", no_notify=True
    )
    assert _read("map") == MapCommand("map", ".", None, summary=False)
    assert _read("map", "--base", "HEAD", "--summary") == MapCommand(
        "map", ".", "HEAD", summary=True
    )


def test_a_command_is_required(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        _ = main([], QUIET)
    assert stopped.value.code == 2
    assert "required: command" in capsys.readouterr().err


def test_outside_a_repository_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as stopped:
        _ = main(["--repo", str(tmp_path), "map"], QUIET)
    assert stopped.value.code == NOT_A_REPOSITORY


def test_gate_needs_an_agent(repo: Path) -> None:
    with pytest.raises(SystemExit) as stopped:
        _ = main(["--repo", str(repo), "gate"], QUIET)
    assert stopped.value.code == NO_AGENT


def test_gate_allows_and_claims_for_the_named_agent(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _staged(repo, BODY_EDIT)
    assert main(["--repo", str(repo), "gate", "--agent", "b"], AS_A) == OK
    assert not capsys.readouterr().err
    owners = librarian_at(repo).who_owns(TOTAL)
    assert [(lease.agent, lease.mode) for lease in owners] == [("b", Mode.BODY)]


def test_gate_takes_the_agent_from_the_environment(repo: Path) -> None:
    _staged(repo, BODY_EDIT)
    assert main(["--repo", str(repo), "gate"], AS_A) == OK
    owners = librarian_at(repo).who_owns(TOTAL)
    assert [lease.agent for lease in owners] == ["a"]


def test_gate_refuses_a_held_symbol(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    found = librarian_at(repo)
    _ = found.claim("b", requests(Mode.BODY, TOTAL), "")
    _staged(repo, BODY_EDIT)
    assert main(["--repo", str(repo), "gate"], AS_A) == REFUSED
    err = capsys.readouterr().err
    assert "b holds body" in err
    assert err == report(found.gate("a", notify=False))


def test_gate_notifies_holders_of_dependents(repo: Path) -> None:
    found = librarian_at(repo)
    _ = found.claim("b", requests(Mode.BODY, AMOUNT), "")
    _staged(repo, SIG_EDIT)
    assert main(["--repo", str(repo), "gate"], AS_A) == OK
    (notice,) = found.notices("b")
    assert "changed the signature of billing.py::total" in notice.message


def test_gate_without_notify_posts_nothing(repo: Path) -> None:
    found = librarian_at(repo)
    _ = found.claim("b", requests(Mode.BODY, AMOUNT), "")
    _staged(repo, SIG_EDIT)
    assert main(["--repo", str(repo), "gate", "--no-notify"], AS_A) == OK
    assert not found.notices("b")


def test_map_writes_the_page(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--repo", str(repo), "map"], QUIET) == OK
    assert capsys.readouterr().out == page(librarian_at(repo).codemap())


def test_map_marks_changes_since_the_base(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["--repo", str(repo), "map", "--base", "HEAD"]
    assert main(argv, QUIET) == OK
    expected = page(librarian_at(repo).codemap("HEAD"))
    assert expected != page(librarian_at(repo).codemap())
    assert capsys.readouterr().out == expected


def test_map_summary_writes_markdown(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--repo", str(repo), "map", "--summary"], QUIET) == OK
    assert capsys.readouterr().out == summary(librarian_at(repo).codemap())

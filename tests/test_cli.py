from typing import Final
lazy from pathlib import Path

import pytest
from ordered.types import FrozenOrderedDict

from librarian.core.claims import AGENT_ENV
from librarian.core.codemap import page, summary
from librarian.core.holds import AgentName, Aspect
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
from tests.support import BILLING, claim, librarian_at, read, stage, symbol

P: Final = "billing.py"
TOTAL: Final = symbol("billing.py::total")
MODULE: Final = symbol("billing.py::")
B: Final = AgentName("b")
AGENT_A: Final = AgentName("a")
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
        "Symbol-level holds for parallel coding agents.",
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
    assert [
        (held.agent, [edit.aspect for edit in held.terms.edits])
        for held in owners
    ] == [("b", [Aspect.BODY])]


def test_gate_takes_the_agent_from_the_environment(repo: Path) -> None:
    _staged(repo, BODY_EDIT)
    assert main(["--repo", str(repo), "gate"], AS_A) == OK
    owners = librarian_at(repo).who_owns(TOTAL)
    assert [held.agent for held in owners] == ["a"]


def test_gate_refuses_a_held_symbol(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    found = librarian_at(repo)
    assert claim(found, "b", Aspect.BODY, TOTAL).ok
    _staged(repo, BODY_EDIT)
    assert main(["--repo", str(repo), "gate"], AS_A) == REFUSED
    err = capsys.readouterr().err
    assert "b writes its body" in err
    assert err == report(found.gate(AGENT_A, notify=False))


def test_gate_notifies_holds_whose_reads_drifted(repo: Path) -> None:
    found = librarian_at(repo)
    assert read(found, "b", MODULE).ok
    _staged(repo, SIG_EDIT)
    assert main(["--repo", str(repo), "gate"], AS_A) == OK
    (notice,) = found.notices(B)
    assert notice.message.startswith(
        "a changed the signature of billing.py::total. Your hold "
    )


def test_gate_without_notify_posts_nothing(repo: Path) -> None:
    found = librarian_at(repo)
    assert read(found, "b", MODULE).ok
    _staged(repo, SIG_EDIT)
    assert main(["--repo", str(repo), "gate", "--no-notify"], AS_A) == OK
    assert not found.notices(B)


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

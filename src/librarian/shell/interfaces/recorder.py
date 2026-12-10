from dataclasses import dataclass
from functools import partial
from os import environ, getpid
from sys import monitoring
from typing import Final, final
lazy from collections.abc import Callable, Generator, Mapping, Sequence
lazy from pathlib import Path
lazy from types import CodeType

import pytest
from ordered.types import FrozenList

lazy from librarian.shell.application import Librarian, record

TOOL: Final = "librarian"
RUN_ENV: Final = "PYTEST_XDIST_TESTRUNUID"
TOOL_IDS: Final = range(6)
NAME: Final = "librarian-recorder"

type Save = Callable[[Mapping[Path, Sequence[CodeType]]], None]


@final
class NoFreeToolError(RuntimeError):
    def __init__(self) -> None:
        super().__init__("every sys.monitoring tool id is in use")


@final
@dataclass(frozen=True, slots=True)
class FixtureRun:
    baseid: str
    codes: FrozenList[CodeType]


def _free_tool() -> int:
    for tool in TOOL_IDS:
        if monitoring.get_tool(tool) is None:
            return tool
    raise NoFreeToolError


@final
class Recorder:
    def __init__(self, save: Save) -> None:
        self._save = save
        self._ran: dict[Path, list[CodeType]] = {}
        self._fixtures: dict[str, list[FixtureRun]] = {}
        self._current: list[CodeType] = []
        self._path: Path | None = None
        self._tool = _free_tool()

    def pytest_configure(self) -> None:
        _ = monitoring.use_tool_id(self._tool, TOOL)
        _ = monitoring.register_callback(
            self._tool, monitoring.events.PY_START, self._started
        )
        monitoring.set_events(self._tool, monitoring.events.PY_START)

    def _stop(self) -> None:
        monitoring.set_events(self._tool, monitoring.events.NO_EVENTS)
        _ = monitoring.register_callback(
            self._tool, monitoring.events.PY_START, None
        )
        monitoring.free_tool_id(self._tool)

    def _started(self, code: CodeType, _offset: int) -> object:
        self._current.append(code)
        return monitoring.DISABLE

    def _enter(self, path: Path) -> None:
        if path == self._path:
            return
        self._path = path
        self._current = self._ran.setdefault(path, [])
        monitoring.restart_events()

    @pytest.hookimpl(wrapper=True)
    def pytest_make_collect_report(
        self, collector: pytest.Collector
    ) -> Generator[None, pytest.CollectReport, pytest.CollectReport]:
        if isinstance(collector, pytest.Module):
            self._enter(collector.path)
        return (yield)

    @pytest.hookimpl(wrapper=True)
    def pytest_fixture_setup(
        self, fixturedef: pytest.FixtureDef[object]
    ) -> Generator[None, object, object]:
        current = self._current
        before = len(current)
        found = yield
        self._fixtures.setdefault(fixturedef.argname, []).append(
            FixtureRun(fixturedef.baseid, FrozenList(current[before:]))
        )
        return found

    def _fixtures_of(self, item: pytest.Function) -> FrozenList[FixtureRun]:
        return FrozenList(
            fixture
            for name in item.fixturenames
            for fixture in self._fixtures.get(name, ())
            if item.nodeid.startswith(fixture.baseid)
        )

    def _fixture_codes(self, item: pytest.Function) -> FrozenList[CodeType]:
        return FrozenList(
            code
            for fixture in self._fixtures_of(item)
            for code in fixture.codes
        )

    @pytest.hookimpl(wrapper=True)
    def pytest_runtest_protocol(
        self, item: pytest.Item
    ) -> Generator[None, object, object]:
        self._enter(item.path)
        current = self._current
        found = yield
        if isinstance(item, pytest.Function):
            current.extend(self._fixture_codes(item))
        return found

    def pytest_sessionfinish(self) -> None:
        self._stop()
        self._save(self._ran)


def pytest_configure(config: pytest.Config) -> None:
    match Librarian.at(config.rootpath, environ):
        case None:
            return
        case librarian:
            run = environ.get(RUN_ENV) or str(getpid())
            recorder = Recorder(partial(record, librarian, run))
            _ = config.pluginmanager.register(recorder, NAME)

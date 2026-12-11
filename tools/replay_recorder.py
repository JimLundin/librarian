from importlib.abc import Loader
from importlib.machinery import ModuleSpec
from importlib.util import module_from_spec, spec_from_file_location
from json import dumps
from os import environ, getpid
from pathlib import Path
from sys import modules
from typing import Final, final
lazy from collections.abc import Iterable, Mapping, Sequence
lazy from types import CodeType, ModuleType

import pytest
from standards_runtime.collections import FrozenList, FrozenOrderedDict
from standards_runtime.records import record

RECORDER_ENV: Final = "LIBRARIAN_REPLAY_RECORDER"
DUMP_ENV: Final = "LIBRARIAN_REPLAY_DUMP"
MODULE: Final = "librarian_replay_recorder"
NAME: Final = "librarian-replay-recorder"
RECORDER: Final = "Recorder"


@final
class NotARecorderError(RuntimeError):
    def __init__(self, path: Path) -> None:
        super().__init__(f"{path} has no Recorder to load")


def _module(path: Path) -> ModuleType:
    match spec_from_file_location(MODULE, path):
        case ModuleSpec(loader=Loader() as loader) as spec:
            module = module_from_spec(spec)
            modules[MODULE] = module
            loader.exec_module(module)
            return module
        case _:
            raise NotARecorderError(path)


def _code(code: CodeType) -> FrozenOrderedDict[str, str | int]:
    return FrozenOrderedDict((
        ("co_filename", code.co_filename),
        ("co_name", code.co_name),
        ("co_firstlineno", code.co_firstlineno),
    ))


@final
@record
class Dump:
    into: Path

    def __call__(
        self,
        ran: Mapping[Path, Sequence[CodeType]],
        opened: Mapping[Path, Iterable[Path]],
    ) -> None:
        files = FrozenList(
            FrozenOrderedDict((
                ("test", str(test)),
                ("codes", FrozenList(_code(code) for code in codes)),
                (
                    "opened",
                    FrozenList(str(path) for path in opened.get(test, ())),
                ),
            ))
            for test, codes in ran.items()
        )
        _ = (self.into / f"{getpid()}.json").write_text(
            dumps(files, default=dict), encoding="utf-8"
        )


def _setting(name: str) -> Path:
    match environ.get(name):
        case str(value):
            return Path(value)
        case _:
            raise KeyError(name)


def pytest_configure(config: pytest.Config) -> None:
    path = _setting(RECORDER_ENV)
    match getattr(_module(path), RECORDER, None):
        case recorder if callable(recorder):
            plugin = recorder(Dump(into=_setting(DUMP_ENV)))
            _ = config.pluginmanager.register(plugin, NAME)
        case _:
            raise NotARecorderError(path)

from functools import partial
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


def _code(code: CodeType) -> Mapping[str, str | int]:
    return {
        "co_filename": code.co_filename,
        "co_name": code.co_name,
        "co_firstlineno": code.co_firstlineno,
    }


def dump(
    into: Path,
    ran: Mapping[Path, Sequence[CodeType]],
    opened: Mapping[Path, Iterable[Path]],
) -> None:
    files = [
        {
            "test": str(test),
            "codes": [_code(code) for code in codes],
            "opened": [str(path) for path in opened.get(test, ())],
        }
        for test, codes in ran.items()
    ]
    _ = (into / f"{getpid()}.json").write_text(dumps(files), encoding="utf-8")


def pytest_configure(config: pytest.Config) -> None:
    path = Path(environ[RECORDER_ENV])
    namespace: Mapping[str, object] = vars(_module(path))
    match namespace.get(RECORDER):
        case recorder if callable(recorder):
            plugin = recorder(partial(dump, Path(environ[DUMP_ENV])))
            _ = config.pluginmanager.register(plugin, NAME)
        case _:
            raise NotARecorderError(path)

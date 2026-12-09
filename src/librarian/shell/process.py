import subprocess
lazy from pathlib import Path

type Completed = subprocess.CompletedProcess[bytes]


def run(*arguments: str, cwd: Path | None = None) -> Completed:
    return subprocess.run(arguments, capture_output=True, cwd=cwd, check=False)


def stream(*arguments: str, cwd: Path) -> None:
    _ = subprocess.run(arguments, cwd=cwd, check=True)

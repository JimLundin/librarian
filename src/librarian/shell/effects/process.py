import subprocess
lazy from pathlib import Path


def stream(*arguments: str, cwd: Path) -> None:
    _ = subprocess.run(arguments, cwd=cwd, check=True)

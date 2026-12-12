from importlib import metadata
from typing import Final

from librarian.core.keys import Version

VERSION: Final = Version(metadata.version("librarian"))

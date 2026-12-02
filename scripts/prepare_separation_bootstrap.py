"""Copy the pinned CPython and pip bootstrap into a share build."""

import hashlib
import shutil
import sys
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

FILES = (
    ("python-3.13.11-embed-amd64.zip",
     "https://www.python.org/ftp/python/3.13.11/python-3.13.11-embed-amd64.zip",
     "1ec066fb61ba5e8c73e29e048cd07c26850f74585e3a116005135b31b8004890"),
    ("pip-25.3-py3-none-any.whl",
     "https://files.pythonhosted.org/packages/44/3c/d717024885424591d5376220b5e836c2d5293ce2011523c9de23ff7bf068/"
     "pip-25.3-py3-none-any.whl",
     "9655943313a94722b7774661c21049070f6bbb0a1516bf02f7c8d5d9201514cd"),
)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main(destination):
    root = Path(__file__).resolve().parents[1]
    local = root / "runtime" / "separation"
    cache = root / ".cache" / "separation-bootstrap"
    cache.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, url, expected in FILES:
        sources = (cache / name, local / name, local / "bootstrap" / name)
        path = next((candidate for candidate in sources
                     if candidate.is_file() and sha(candidate) == expected), None)
        if path is None:
            path = cache / name
            pending = path.with_suffix(".part")
            with urlopen(url, timeout=45) as response, pending.open("wb") as writer:
                shutil.copyfileobj(response, writer)
            if sha(pending) != expected:
                raise ValueError(f"Unexpected SHA-256 for {name}")
            pending.replace(path)
        paths.append(path)
    destination.mkdir(parents=True)
    with ZipFile(paths[0]) as archive:
        archive.extractall(destination)
    shutil.copy2(paths[1], destination)


if __name__ == "__main__":
    main(Path(sys.argv[1]))

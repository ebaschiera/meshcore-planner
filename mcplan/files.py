"""Cache files shared by worker processes and by the web app container."""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from pathlib import Path


class Unavailable(OSError):
    """An outside service did not give data that are needed and not in the cache."""


@contextmanager
def replacing(path: Path):
    """Temporary path that takes the place of ``path`` when the block succeeds: readers never see half a
    file, and two processes writing the same one do not take each other's temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.part")
    try:
        yield tmp
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)

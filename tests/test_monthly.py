"""The monthly refresh of the data, with false commands in place of python and gcloud."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
BUCKET = "gs://some-bucket"


@pytest.fixture
def host(tmp_path):
    """A copy of the scripts with an almost empty cache. -> function that runs the refresh."""
    shutil.copytree(SCRIPTS, tmp_path / "scripts")
    for d in ("sites/v0", "dem", "landcover", "solar", "osm_local", "dem_fine"):
        (tmp_path / "cache" / d).mkdir(parents=True)

    def command(path: Path, body: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)

    command(tmp_path / ".venv/bin/python", '[ "$1" = -c ] && echo sites/v0; exit 0\n')
    calls = tmp_path / "calls"

    def run(gcloud: str = "", **env) -> tuple[int, str, str]:
        command(tmp_path / "bin/gcloud", f'echo "$@" >> "{calls}"\n{gcloud}\n')
        r = subprocess.run([tmp_path / "scripts/update_local_data.sh"], timeout=30,
                           env={"PATH": f"{tmp_path}/bin:{os.environ['PATH']}", **env})
        return (r.returncode, calls.read_text() if calls.exists() else "",
                (tmp_path / "cache/update_local_data.log").read_text())
    return run


def test_refresh_copies_to_the_cloud_only_when_asked(host):
    code, calls, log = host()
    assert (code, calls) == (0, "") and "esito 0" in log


def test_refresh_then_copy(host):
    code, calls, log = host("echo Copying file://x to gs://y >&2", MCPLAN_CLOUD_CACHE=BUCKET)
    lines = calls.splitlines()
    assert code == 0 and "esito 0" in log
    assert len(lines) == 6 and lines[0].endswith(f"cache/sites/v0 {BUCKET}/sites/v0")
    assert lines[-1].endswith(f"{BUCKET}/osm_local/meta.json")       # last: it says which area is covered
    assert "solar" not in calls         # exact coordinates, which the bucket deletes
    assert "Copying" not in log         # thousands of lines


def test_failed_copy_is_reported(host):
    code, calls, log = host("echo no permission >&2; exit 1", MCPLAN_CLOUD_CACHE=BUCKET)
    assert code == 1 and "copia nel cloud non riuscita" in log and "esito 1" in log
    assert "no permission" in log and "meta.json" not in calls.splitlines()[-1].split()[-1]

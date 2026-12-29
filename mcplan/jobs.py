"""The calculations asked through the web app: their files, and the command that runs one.

Run: python -m mcplan.jobs ID
Each calculation is a folder, <MCPLAN_OUT>/jobs/<ID>/: params.json (the form), config.json (the
scenario), state.json, log.txt, report.html and, once its owner shares it, sharing.json. The web app creates it with status "queued" and a launcher
(launch.py) starts this command, as a process at home and as a Cloud Run job on Google Cloud. From then
on only this command writes the state, until the calculation is over.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import signal
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from . import ENGINE_VERSION
from .files import replacing

# the planner is imported by run(): the web app uses this module too and does not need it in memory

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get("MCPLAN_OUT", ROOT / "out"))
JOBS = OUT / "jobs"
ACTIVE = ("queued", "running")
# Seconds between two writes of the log, 0 = every line at once. A bucket has no append: each write
# sends the whole file again, and the same object accepts about one write a second
LOG_EVERY_S = float(os.environ.get("MCPLAN_LOG_EVERY_S", 0))

_lock = threading.RLock()     # reentrant: the SIGTERM handler may interrupt a save in the same thread


class NotFound(LookupError):
    """No calculation with this identifier."""


def folder(jid: str) -> Path:
    if not (jid.isascii() and jid.isalnum()):
        raise NotFound(jid)
    return JOBS / jid


def load(jid: str) -> dict:
    try:
        return json.loads((folder(jid) / "state.json").read_text())
    except FileNotFoundError:
        raise NotFound(jid) from None


def save(jid: str, **kw) -> dict:
    """Update some fields of the state."""
    with _lock:
        p = folder(jid) / "state.json"
        st = {**(json.loads(p.read_text()) if p.exists() else {}), **kw}
        with replacing(p) as tmp:
            tmp.write_text(json.dumps(st, ensure_ascii=False))
        return st


class Log:
    """log.txt of a calculation, written at most once every LOG_EVERY_S seconds."""

    def __init__(self, jid: str):
        self.path = folder(jid) / "log.txt"
        self.text = ""
        self.timer: threading.Timer | None = None

    def __call__(self, msg) -> None:
        with _lock:
            self.text += f"{datetime.now():%H:%M:%S} {msg}\n"
            if not LOG_EVERY_S:
                self.flush()
            elif self.timer is None:
                self.timer = threading.Timer(LOG_EVERY_S, self.flush)
                self.timer.daemon = True
                self.timer.start()

    def flush(self) -> None:
        with _lock:
            if self.timer is not None:
                self.timer.cancel()
                self.timer = None
            self.path.write_text(self.text)


def compress(page: Path) -> None:
    """report.html becomes report.html.gz, half the size: with many users they fill the disk."""
    with replacing(page.with_name(page.name + ".gz")) as tmp:
        tmp.write_bytes(gzip.compress(page.read_bytes(), 6))
    page.unlink()


def read_report(jid: str) -> str | None:
    """The page of a finished calculation, None when there is none. Before 2026-12-29 it was not compressed."""
    try:
        return gzip.decompress((folder(jid) / "report.html.gz").read_bytes()).decode()
    except FileNotFoundError:
        pass
    try:
        return (folder(jid) / "report.html").read_text()
    except FileNotFoundError:
        return None


def _summary(data: dict, place_label) -> dict:
    c1 = data["chains"][0]
    return {"new": c1["new"], "worst": c1["worst"], "verdict": c1["worstVerdict"],
            "covered": data["coverage"]["covered"], "solid": data["coverage"]["solid"],
            "proven": c1["proven"], "robust": c1.get("robust", False),
            "route": " → ".join(place_label(data["sites"][k]) for k in c1["nodes"])}


def run(jid: str) -> str:
    """Run a queued calculation and return its final status: done, nochain or error."""
    st = load(jid)
    if st.get("status") != "queued":      # a second start would overwrite a finished report
        raise ValueError(f"calculation {jid} is {st.get('status')}, not queued")
    t0, log = time.time(), Log(jid)

    def finish(status: str, **kw) -> str:
        log.flush()                       # before the state: whoever sees the end finds the whole log
        save(jid, status=status, seconds=round(time.time() - t0), **kw)
        return status

    def interrupted(signum, frame):
        # Cloud Run warns with SIGTERM ten seconds before it kills a task out of time. Leave at once:
        # an exception would wait for the worker processes to finish what they are doing
        log("interrotto")
        finish("error", error="calcolo interrotto: tempo massimo superato o servizio fermato")
        os._exit(1)

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, interrupted)
    save(jid, status="running", started=datetime.now().isoformat(timespec="seconds"), engine=ENGINE_VERSION)
    try:
        from . import report, search
        try:
            data = report.build(json.loads((folder(jid) / "config.json").read_text()), log=log)
            page = folder(jid) / "report.html"
            report.render(data, page)
            compress(page)
            return finish("done", summary=_summary(data, report.place_label))
        except report.NoChain as e:
            log(e)
            return finish("nochain", error=str(e))
        except search.MemoryLimit as e:   # stopped before the kernel kills the process
            log(e)
            return finish("error", error=str(e))
    except Exception as e:
        log(traceback.format_exc())
        return finish("error", error=f"{type(e).__name__}: {e}")


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m mcplan.jobs", description="Run a calculation of the web app")
    ap.add_argument("id", help="identifier of a queued calculation")
    jid = ap.parse_args().id
    try:
        status = run(jid)
    except (NotFound, ValueError) as e:
        print(f"cannot run {jid}: {type(e).__name__} {e}", file=sys.stderr)
        return 2
    print(f"{jid}: {status}")             # no names or coordinates: on Google Cloud this ends up in the logs
    return 1 if status == "error" else 0


if __name__ == "__main__":
    sys.exit(main())

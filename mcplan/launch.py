"""How the web app starts a calculation (``python -m mcplan.jobs ID``): as a process of this machine, one
at a time, or as an execution of a Cloud Run job when MCPLAN_CLOUD_JOB names one
(projects/PROJECT/locations/REGION/jobs/NAME)."""
from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from datetime import datetime, timezone

from . import jobs

CLOUD_JOB = os.environ.get("MCPLAN_CLOUD_JOB", "")
INTERRUPTED = "interrotto da un riavvio del servizio"
# Longest a calculation may take on this machine, the same as the Cloud Run job (infra/modules/planner/job.tf)
TIMEOUT_S = float(os.environ.get("MCPLAN_JOB_TIMEOUT_S", 1800))
MAX_RESTARTS = 1            # a calculation that brings the service down must not do it for ever


class LaunchError(RuntimeError):
    """The calculation could not be started."""


class Local:
    """A queue and one process at a time (RAM on mussu2)."""

    def __init__(self):
        self.q: "queue.Queue[str]" = queue.Queue()
        self.proc: subprocess.Popen | None = None
        self.stopping = False

    def startup(self) -> None:
        # the queue was in memory: fill it again, what was running first
        found = []
        for p in jobs.JOBS.glob("*/state.json"):
            try:
                st = jobs.load(p.parent.name)
                if st.get("status") in jobs.ACTIVE:
                    found.append((st["status"] != "running", st.get("created") or "", p.parent.name, st))
            except (OSError, ValueError, jobs.NotFound):
                pass
        for waiting, _, jid, st in sorted(found, key=lambda f: f[:3]):
            try:
                if not waiting:
                    restarts = st.get("restarts", 0)
                    if restarts >= MAX_RESTARTS:
                        jobs.save(jid, status="error", error=INTERRUPTED)
                        continue
                    jobs.save(jid, status="queued", restarts=restarts + 1)
                self.q.put(jid)
            except OSError:
                traceback.print_exc()
        threading.Thread(target=self._loop, daemon=True).start()

    def shutdown(self) -> None:
        self.stopping = True
        if self.proc and self.proc.poll() is None:
            self._kill()

    def start(self, jid: str) -> None:
        self.q.put(jid)

    def _kill(self) -> None:
        """Stop the calculation and its worker processes. Not SIGTERM: the calculation would write that it
        failed, and startup() would not put it back in the queue."""
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def ahead(self, jid: str) -> int:
        """Calculations that end before this one starts."""
        with self.q.mutex:
            queued = list(self.q.queue)
        if jid not in queued:
            return 0
        return queued.index(jid) + (self.proc is not None and self.proc.poll() is None)

    def refresh(self, st: dict) -> dict:
        return st                                           # _loop sees the process end

    def _loop(self) -> None:
        while not self.stopping:
            jid = self.q.get()
            try:
                self.run(jid)
            except Exception:                               # never let the thread die
                traceback.print_exc()

    def run(self, jid: str) -> None:
        if self.stopping:
            return
        self.proc = subprocess.Popen([sys.executable, "-m", "mcplan.jobs", jid], cwd=jobs.ROOT,
                                     start_new_session=True)
        if self.stopping:                                   # shutdown() may have come before the process
            self._kill()
        try:
            code, late = self.proc.wait(TIMEOUT_S), False
        except subprocess.TimeoutExpired:
            late = True
        self._kill()                                        # also the workers a dead calculation leaves behind
        self.proc.wait()
        if self.stopping:
            return                                          # startup() will find it unfinished
        if jobs.load(jid).get("status") not in jobs.ACTIVE:
            return
        if late:
            jobs.save(jid, status="error", error=f"calcolo fermato: ha superato il tempo massimo di {TIMEOUT_S / 60:.0f} minuti")
        else:                                               # it died without a word
            why = "probabilmente per memoria insufficiente" if code == -signal.SIGKILL else f"codice {code}"
            jobs.save(jid, status="error", error=f"il calcolo si è interrotto ({why})")


class CloudRun:
    """One execution of the job per calculation. Nothing is kept in memory: the web app may stop and start
    again, or have no instance at all, while calculations run."""

    API = "https://run.googleapis.com/v2/"
    TOKEN_URL = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
    CHECK_EVERY_S = 20          # per calculation: the page asks for the state every 2 s
    # An execution that ended this long ago without a final state died (out of memory, for example). Not
    # sooner: the bucket mounted as a folder may show a state some seconds old
    DEAD_AFTER_S = 120
    MAX_AGE_S = 3600            # twice the timeout of the job: dead even if Google does not answer

    def __init__(self, job: str):
        self.job = job
        self.checked: dict[str, float] = {}

    def startup(self) -> None:
        pass

    def shutdown(self) -> None:
        pass

    def _call(self, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(self.TOKEN_URL, headers={"Metadata-Flavor": "Google"})
        with urllib.request.urlopen(req, timeout=5) as r:
            token = json.load(r)["access_token"]
        req = urllib.request.Request(self.API + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)

    def start(self, jid: str) -> None:
        try:
            op = self._call(f"{self.job}:run", {"overrides": {"containerOverrides": [{"args": [jid]}]}})
        except (OSError, ValueError, KeyError) as e:
            raise LaunchError(str(e)) from e
        # in a file of its own: the state now belongs to the calculation
        name = (op.get("metadata") or {}).get("name", "")
        if "/executions/" in name:
            (jobs.folder(jid) / "execution.txt").write_text(name)

    def ahead(self, jid: str) -> int:
        return 0

    def refresh(self, st: dict) -> dict:
        """The state, set to "error" when the calculation is over without having said so."""
        jid = st["id"]
        if st.get("status") not in jobs.ACTIVE:
            self.checked.pop(jid, None)
            return st
        if time.monotonic() - self.checked.get(jid, float("-inf")) < self.CHECK_EVERY_S:
            return st
        self.checked[jid] = time.monotonic()
        if not self._dead(jid):
            return st
        st = jobs.load(jid)                                 # it may have ended in the meantime
        if st.get("status") not in jobs.ACTIVE:
            return st
        return jobs.save(jid, status="error", error="il calcolo si è interrotto, forse per memoria insufficiente")

    def _dead(self, jid: str) -> bool:
        try:
            # file time, not "created": that is local time and jumps by an hour twice a year
            if time.time() - (jobs.folder(jid) / "config.json").stat().st_mtime > self.MAX_AGE_S:
                return True
            ended = self._call((jobs.folder(jid) / "execution.txt").read_text()).get("completionTime")
            if not ended:
                return False
            age = datetime.now(timezone.utc) - datetime.fromisoformat(ended)
        except (OSError, ValueError, KeyError):
            return False                                    # unknown: ask again later
        return age.total_seconds() > self.DEAD_AFTER_S


def choose() -> Local | CloudRun:
    if CLOUD_JOB:
        return CloudRun(CLOUD_JOB)
    if os.environ.get("K_SERVICE"):
        # the web service has no CPU between two requests: a calculation there would never end
        raise RuntimeError("MCPLAN_CLOUD_JOB is required on Cloud Run")
    return Local()

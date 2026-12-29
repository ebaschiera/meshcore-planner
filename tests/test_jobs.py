"""Running a calculation outside the web app: the command, the local queue, the Cloud Run job."""
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest

from mcplan import auth, jobs, launch, report, search, webapp
from mcplan.webapp import JobParams

from starlette.requests import Request

REQUEST = Request({"type": "http", "method": "POST", "headers": [], "client": ("127.0.0.1", 1)})

DATA = {"chains": [{"new": 1, "worst": 12.5, "worstVerdict": "reliable", "proven": True, "robust": True, "nodes": ["a", "b"]}],
        "coverage": {"covered": False, "solid": False}, "sites": {"a": "Uno", "b": "Due"}}
JOB = "projects/p/locations/r/jobs/mcplan-report"
EXE = f"{JOB}/executions/mcplan-report-x1"


@pytest.fixture(autouse=True)
def storage(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "JOBS", tmp_path / "jobs")
    monkeypatch.setattr(webapp, "USERS", tmp_path / "users")
    keep = signal.getsignal(signal.SIGTERM)
    yield
    signal.signal(signal.SIGTERM, keep)


def queued(jid="job1", age_s=0, **kw):
    jobs.folder(jid).mkdir(parents=True)
    (jobs.folder(jid) / "config.json").write_text('{"x": 1}')
    os.utime(jobs.folder(jid) / "config.json", (time.time() - age_s,) * 2)
    created = "2026-03-29T01:59:00"                           # says nothing about the age
    return jobs.save(jid, **{"id": jid, "owner": "ann", "status": "queued", "created": created, **kw})


# ---------- the command ----------
def test_a_calculation_saves_report_log_and_summary(monkeypatch):
    queued()
    seen = {}

    def build(cfg, log):
        seen.update(cfg=cfg, status=jobs.load("job1")["status"])
        log("a"), log("b")
        return DATA

    monkeypatch.setattr(report, "build", build)
    monkeypatch.setattr(report, "render", lambda data, out: out.write_text("report"))
    monkeypatch.setattr(report, "place_label", lambda s: s)
    assert jobs.run("job1") == "done"
    st = jobs.load("job1")
    assert seen == {"cfg": {"x": 1}, "status": "running"}
    assert st["status"] == "done" and st["owner"] == "ann" and st["summary"]["route"] == "Uno → Due"
    assert [x[9:] for x in (jobs.folder("job1") / "log.txt").read_text().splitlines()] == ["a", "b"]
    with pytest.raises(ValueError, match="not queued"):       # a second start does not touch the result
        jobs.run("job1")
    assert jobs.load("job1") == st


@pytest.mark.parametrize("error, status, text", [
    (report.NoChain("nessuna catena"), "nochain", "nessuna catena"),
    (search.MemoryLimit("memoria"), "error", "memoria"),
    (KeyError("x"), "error", "KeyError"),
])
def test_failures_end_in_the_state(monkeypatch, error, status, text):
    queued()

    def build(cfg, log):
        raise error

    monkeypatch.setattr(report, "build", build)
    assert jobs.run("job1") == status
    assert text in jobs.load("job1")["error"] and (jobs.folder("job1") / "log.txt").read_text()


def test_the_command_refuses_unknown_ids(monkeypatch, capsys):
    for jid in ("missing", "../etc", ""):
        monkeypatch.setattr(sys, "argv", ["jobs", jid])
        assert jobs.main() == 2
    with pytest.raises(jobs.NotFound):
        jobs.folder("a/b")


def test_the_log_is_written_in_groups(monkeypatch):
    queued()
    monkeypatch.setattr(jobs, "LOG_EVERY_S", 0.2)
    log, path = jobs.Log("job1"), jobs.folder("job1") / "log.txt"
    for i in range(20):
        log(i)
    assert not path.exists()
    time.sleep(0.5)                                           # written even when nothing else is logged
    assert len(path.read_text().splitlines()) == 20
    log("last")
    log.flush()
    assert path.read_text().endswith("last\n")


SLOW = """
import sys, time
from mcplan import jobs, report
def build(cfg, log):
    log("started")
    time.sleep(60)
report.build = build
jobs.run(sys.argv[1])
"""


def test_sigterm_leaves_a_final_state():
    queued()
    proc = subprocess.Popen([sys.executable, "-c", SLOW, "job1"], cwd=jobs.ROOT,
                            env={**os.environ, "MCPLAN_OUT": str(jobs.JOBS.parent), "MCPLAN_LOG_EVERY_S": "30"})
    for _ in range(100):
        if jobs.load("job1")["status"] == "running":
            break
        time.sleep(0.1)
    time.sleep(1.5)
    proc.send_signal(signal.SIGTERM)
    assert proc.wait(timeout=5) == 1
    st = jobs.load("job1")
    assert st["status"] == "error" and "interrotto" in st["error"]
    assert "started" in (jobs.folder("job1") / "log.txt").read_text()


# ---------- at home ----------
def test_local_runs_the_command_and_notices_a_process_that_dies(monkeypatch):
    queued()
    real, seen = subprocess.Popen, []

    def popen(cmd, **kw):
        seen.append(cmd)
        return real([sys.executable, "-c", "import os; os.kill(os.getpid(), 9)"], **kw)

    monkeypatch.setattr(launch.subprocess, "Popen", popen)
    launch.Local().run("job1")
    assert seen == [[sys.executable, "-m", "mcplan.jobs", "job1"]]
    st = jobs.load("job1")
    assert st["status"] == "error" and "memoria" in st["error"]


def fake_process(monkeypatch, code):
    real = subprocess.Popen
    monkeypatch.setattr(launch.subprocess, "Popen", lambda cmd, **kw: real([sys.executable, "-c", code], **kw))


def test_local_restart_queues_again_what_was_in_progress(monkeypatch):
    queued("late", created="2026-01-01T10:02:00"), queued("early", created="2026-01-01T10:01:00")
    queued("cut", status="running", created="2026-01-01T10:03:00"), queued("over", status="done")
    queued("again", status="running", restarts=1)             # the second time it is not tried again
    monkeypatch.setattr(launch.Local, "_loop", lambda self: None)
    local = launch.Local()
    local.startup()
    assert list(local.q.queue) == ["cut", "early", "late"]
    assert [local.ahead(j) for j in ("cut", "early", "late", "over")] == [0, 1, 2, 0]
    assert jobs.load("cut")["status"] == "queued" and jobs.load("cut")["restarts"] == 1
    assert jobs.load("over")["status"] == "done" and "restarts" not in jobs.load("early")
    assert jobs.load("again")["status"] == "error" and "riavvio" in jobs.load("again")["error"]


def gone(pid):
    """Whether a process ended. A zombie counts: nobody may be there to collect it."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] == "Z"
    except FileNotFoundError:
        return True


def wait_for(check, s=10):
    end = time.monotonic() + s
    while not check() and time.monotonic() < end:
        time.sleep(0.05)
    return check()


STUCK = """
import signal, subprocess, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
open({path!r}, "w").write(str(child.pid) + ".")
time.sleep(60)
"""


def test_local_stops_a_calculation_out_of_time_with_its_workers(monkeypatch, tmp_path):
    queued(status="running")
    pid = tmp_path / "pid"
    fake_process(monkeypatch, STUCK.format(path=str(pid)))
    monkeypatch.setattr(launch, "TIMEOUT_S", 2)
    launch.Local().run("job1")
    assert "tempo massimo" in jobs.load("job1")["error"] and jobs.load("job1")["status"] == "error"
    worker = pid.read_text().rstrip(".")
    assert wait_for(lambda: gone(worker))


def test_local_shutdown_leaves_the_calculation_to_the_next_start(monkeypatch, tmp_path):
    queued(status="running")
    pid = tmp_path / "pid"
    fake_process(monkeypatch, STUCK.format(path=str(pid)))
    local = launch.Local()
    thread = threading.Thread(target=local.run, args=("job1",))
    thread.start()
    assert wait_for(lambda: pid.exists() and pid.read_text().endswith("."))
    local.shutdown()
    thread.join(5)
    assert not thread.is_alive() and jobs.load("job1")["status"] == "running"
    local.run("job1")                                         # nothing starts any more
    assert jobs.load("job1")["status"] == "running"


# ---------- on Cloud Run ----------
@pytest.fixture
def cloud(monkeypatch):
    c = launch.CloudRun(JOB)
    c.calls, c.answer = [], {}

    def call(path, body=None):
        c.calls.append((path, body))
        if isinstance(c.answer, Exception):
            raise c.answer
        return c.answer

    monkeypatch.setattr(c, "_call", call)
    return c


def test_cloud_start_passes_only_the_id(cloud):
    queued()
    cloud.answer = {"name": "operations/1", "metadata": {"name": EXE}}
    cloud.start("job1")
    assert cloud.calls == [(f"{JOB}:run", {"overrides": {"containerOverrides": [{"args": ["job1"]}]}})]
    assert (jobs.folder("job1") / "execution.txt").read_text() == EXE


def ago(s):
    return (datetime.now(timezone.utc) - timedelta(seconds=s)).strftime("%Y-%m-%dT%H:%M:%S.%f") + "Z"


@pytest.mark.parametrize("answer, age_s, status", [
    ({}, 60, "running"),                                      # still running
    ({"completionTime": ago(5)}, 60, "running"),              # just ended: the state may be on its way
    ({"completionTime": ago(600)}, 900, "error"),             # ended long ago without saying so
    (urllib.error.URLError("down"), 60, "running"),           # Google does not answer: not a verdict
    ({}, 4000, "error"),                                      # older than any execution can be
])
def test_cloud_finds_dead_calculations(cloud, answer, age_s, status):
    st = queued(age_s=age_s, status="running")
    (jobs.folder("job1") / "execution.txt").write_text(EXE)
    cloud.answer = answer
    assert cloud.refresh(st)["status"] == status == jobs.load("job1")["status"]


def test_cloud_does_not_overwrite_a_result_that_just_arrived(cloud):
    old = queued(age_s=900, status="running")
    (jobs.folder("job1") / "execution.txt").write_text(EXE)
    jobs.save("job1", status="done")
    cloud.answer = {"completionTime": ago(600)}
    assert cloud.refresh(old)["status"] == "done" == jobs.load("job1")["status"]


def test_cloud_asks_google_once_in_a_while(cloud):
    st = queued(status="running")
    (jobs.folder("job1") / "execution.txt").write_text(EXE)
    for _ in range(10):
        cloud.refresh(st)
    assert len(cloud.calls) == 1


def test_a_failed_start_leaves_no_trace(cloud, monkeypatch):
    monkeypatch.setattr(webapp, "launcher", cloud)
    monkeypatch.setattr(auth, "AUDIENCE", "x")
    cloud.answer = urllib.error.URLError("down")
    ann = auth.User("ann", "ann@example.com")
    with pytest.raises(webapp.HTTPException) as e:
        webapp.create_job(REQUEST, JobParams(lat=46.0, lon=12.0), ann)
    assert e.value.status_code == 503 and not list(jobs.JOBS.iterdir())
    assert webapp.me(ann)["used_today"] == 0 and webapp.list_jobs(ann) == []


def test_cloud_run_needs_a_job_to_start(monkeypatch):
    assert isinstance(launch.choose(), launch.Local)
    monkeypatch.setenv("K_SERVICE", "mcplan-web")
    with pytest.raises(RuntimeError, match="MCPLAN_CLOUD_JOB"):
        launch.choose()
    monkeypatch.setattr(launch, "CLOUD_JOB", JOB)
    assert isinstance(launch.choose(), launch.CloudRun)


def test_web_app_does_not_load_the_planner():
    code = "import sys, mcplan.webapp; sys.exit('numpy' in sys.modules or 'mcplan.search' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], cwd=jobs.ROOT).returncode == 0

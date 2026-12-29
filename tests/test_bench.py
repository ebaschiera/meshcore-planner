import json
from types import SimpleNamespace as NS

from mcplan import bench
from mcplan.webapp import JobParams, make_cfg


def test_cases_are_valid_web_calculations():
    cases = bench.load_cases()
    assert {"montagna", "collegata", "nessuna", "lunga_innsbruck"} <= set(cases)
    for params in cases.values():
        assert make_cfg(JobParams(**params))["target"]


def test_summary_is_plain_json():
    score = NS(cost=2.0, new=2, weak_predicted=0, neg_worst=-16.64, walk_q=4)
    chain = [NS(name="A"), NS(name="B")]
    res = bench.summary([(score, [], chain)], {1: 0, 2: 0}, 7, NS(pareto=[0], redundant=None))
    assert res["chain"] == ["A", "B"] and res["margin_db"] == 16.6 and res["pairs"] == 1
    assert json.loads(json.dumps(res)) == res
    assert bench.summary([], {}, 0, None)["chain"] == []


def _run(**kw):
    r = {"case": "x", "radius_km": 15.0, "extra_new": None, "pairs": 100, "chain": ["A"], "seconds": 1.0, **kw}
    return {"data": {"engine": "1", "map": "m"}, "results": [r]}


def test_compare_ignores_times_and_reports_results():
    assert bench.compare(_run(), _run(seconds=9.0)) == ["x 15.0: uguale"]
    line, = bench.compare(_run(), _run(pairs=50, chain=["B"]))
    assert "chain ['A'] → ['B']" in line and "(-50%)" in line


def test_compare_warns_when_the_data_changed():
    new = _run()
    new["data"] = {"engine": "2", "map": "other"}
    lines = bench.compare(_run(), new)
    assert len(lines) == 2 and lines[0].startswith("ATTENZIONE: map")


def test_a_case_that_hangs_is_stopped(monkeypatch):
    real = bench.subprocess.Popen
    monkeypatch.setattr(bench.subprocess, "Popen",
                        lambda cmd, **kw: real([bench.sys.executable, "-c", "import time; time.sleep(60)"], **kw))
    res = bench.run_case("x", {"params": {}, "extra_new": None, "workers": 1}, timeout=0.5)
    assert res["error"].startswith("interrotto (oltre")

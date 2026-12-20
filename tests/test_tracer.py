import os
import sys

import pytest

from flowtrack import TraceConfig, Tracer, trace
from flowtrack.source import highlight

import sample_code as sc

HERE = os.path.dirname(__file__)


@pytest.fixture(autouse=True, params=["monitoring", "settrace"])
def backend(request):
    if request.param == "monitoring" and not hasattr(sys, "monitoring"):
        pytest.skip("sys.monitoring needs Python 3.12+")
    global BACKEND
    BACKEND = request.param
    yield request.param


BACKEND = "auto"


def record(fn, *args, track=True, **cfg):
    config = TraceConfig(include=[HERE], track_variable_changes=track, backend=BACKEND, **cfg)
    t = Tracer(config, label="test")
    t.start()
    try:
        fn(*args)
    except Exception as exc:
        t.stop()
        t.record_exception(exc)
    else:
        t.stop()
    d = t.to_dict()
    assert d["backend"] == BACKEND
    return d


def by_name(d, name):
    return [c for c in d["calls"] if c["name"] == name]


def test_call_tree_in_execution_order():
    d = record(sc.pipeline, 3)
    root = d["calls"][0]
    (pipe,) = [d["calls"][i] for i in root["children"]]
    assert pipe["name"] == "pipeline"
    assert [d["calls"][i]["name"] for i in pipe["children"]] == ["load", "enrich", "report"]
    assert all(c["duration_ms"] is not None for c in d["calls"])


def test_arguments_return_and_locals():
    d = record(sc.pipeline, 2)
    (enrich,) = by_name(d, "enrich")
    args = dict(enrich["args"])
    assert args["factor"] == {"t": "int", "v": 2}
    assert args["rows"]["len"] == 2
    ret = dict(enrich["ret"]["entries"])
    assert ret["total"] == {"t": "int", "v": 20}  # (0 + 10) * 2
    assert dict(enrich["locals"])["total"]["v"] == 20


def test_data_flow_follows_returned_objects():
    d = record(sc.pipeline, 2)
    ids = {c["name"]: c["id"] for c in d["calls"][1:]}
    flows = {(f["from"], f["to"], f["arg"]) for f in d["flows"]}
    assert (ids["load"], ids["enrich"], "rows") in flows
    assert (ids["enrich"], ids["report"], "data") in flows
    (report,) = by_name(d, "report")
    assert dict(report["args"])["data"]["origin"]["call"] == ids["enrich"]


def test_variable_changes_and_executed_lines():
    d = record(sc.pipeline, 3)
    (enrich,) = by_name(d, "enrich")
    totals = [v["value"]["v"] for v in enrich["vars"] if v["name"] == "total"]
    assert totals == [0, 20, 60]
    assert max(enrich["lines"].values()) >= 3  # loop body ran 3 times


def test_variable_tracking_is_opt_in():
    d = record(sc.pipeline, 3, track=False)
    assert all(not c["vars"] for c in d["calls"])
    d = record(sc.pipeline, 3, track=["sample_code.enrich"])
    assert by_name(d, "enrich")[0]["vars"] and not by_name(d, "load")[0]["vars"]


def test_exception_origin_and_propagation():
    d = record(sc.explode, [1, 0])
    (ex,) = by_name(d, "explode")
    assert ex["exception"]["type"] == "ZeroDivisionError"
    assert ex["exception"]["origin"] is True
    assert ex["ret"] is None
    assert d["exception"]["call"] == ex["id"]
    assert dict(ex["exception"]["locals"])["x"]["v"] == 0


def test_caught_exception_is_not_marked_as_raised_by_catcher():
    d = record(sc.guarded, [0])
    (g,) = by_name(d, "guarded")
    (ex,) = by_name(d, "explode")
    assert ex["exception"] is not None  # raised inside explode
    assert g["exception"] is None and g["handled"]  # caught in guarded
    assert g["ret"] == {"t": "list", "len": 0, "items": []}


def test_secrets_are_redacted():
    d = record(sc.login, "ann", "hunter2")
    (c,) = by_name(d, "login")
    assert dict(c["args"])["password"] == {"t": "str", "redacted": True}
    assert dict(c["locals"])["token"]["redacted"] is True
    assert "hunter2" not in str(d)


def test_source_snapshot_and_highlighting():
    d = record(sc.pipeline, 1)
    (enrich,) = by_name(d, "enrich")
    src = d["sources"][enrich["key"]]
    assert src["code"].startswith("def enrich(rows, factor):")
    assert src["assigns"]["total"]
    assert src["spans"]
    html = highlight(src["code"])
    assert len(html) == src["end"] - src["start"] + 1
    assert '<span class="kw">def</span>' in html[0]


def test_limits():
    d = record(sc.pipeline, 200, max_items=5, track=False)
    (load,) = by_name(d, "load")
    assert load["ret"]["len"] == 200 and len(load["ret"]["items"]) == 5 and load["ret"]["more"] == 195


def test_trace_context_manager_saves(tmp_path):
    db = tmp_path / "t.sqlite3"
    with trace("ctx", db=str(db), include=[HERE], backend=BACKEND) as t:
        sc.pipeline(2)
    from flowtrack import get_store

    stored = get_store(str(db)).get(t.id)
    assert stored["label"] == "ctx"
    assert [c["name"] for c in stored["calls"][1:4]] == ["pipeline", "load", "enrich"]


def test_threads_do_not_mix():
    import threading

    results = {}

    def worker(n):
        results[n] = record(sc.pipeline, n, track=False)

    threads = [threading.Thread(target=worker, args=(n,)) for n in (1, 2, 3, 4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    for n, d in results.items():
        assert len(d["calls"]) == 5
        assert by_name(d, "load")[0]["ret"]["len"] == n


def test_error_inside_generator_expression_shows_its_variable():
    d = record(sc.explode_lazily, [2, 0])
    (ex,) = by_name(d, "explode_lazily")
    assert ex["exception"]["type"] == "ZeroDivisionError"
    assert dict(ex["exception"]["locals"])["x"]["v"] == 0

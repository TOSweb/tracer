"""Fix 1 (cheap step-by-step history) and fix 2 (threads are followed)."""
import os
import sys
import threading

import pytest

from flowtrack import TraceConfig, Tracer
from flowtrack.tracer import line_names

import sample_threads as st

HERE = os.path.dirname(os.path.abspath(__file__))
needs_monitoring = pytest.mark.skipif(not hasattr(sys, "monitoring"), reason="Python 3.12+")


def record(fn, *args, backend="monitoring", **cfg):
    t = Tracer(TraceConfig(include=[HERE], backend=backend, **cfg)).start()
    try:
        out = fn(*args)
    finally:
        t.stop()
    return t, out


def history(t, name, var):
    call = next(c for c in t.calls if c["name"] == name)
    return call, [(e["line"], e["hit"], e["value"].get("v")) for e in call["vars"] if e["name"] == var]


def test_line_names_lists_only_names_on_that_line():
    by_line, _ = line_names(st.long_loop.__code__)
    first = st.long_loop.__code__.co_firstlineno
    assert set(by_line[first + 1]) == {"total"}            # total = 0
    assert {"total", "i"} <= set(by_line[first + 4])       # total += i
    assert "seen" not in by_line[first + 4]


@pytest.mark.parametrize("backend", ["monitoring", "settrace"])
def test_long_loops_are_sampled_but_final_value_kept(backend):
    t, out = record(st.long_loop, 500, backend=backend, track_variable_changes=True)
    call, total = history(t, "long_loop", "total")
    assert call.get("vars_sampled")
    hits = [h for _, h, _ in total]
    assert max(hits) == 500
    assert all(h <= 50 or h % 10 == 0 or h == 500 for h in hits)
    assert total[-1][2] == out == sum(range(500))      # last value always recorded
    assert len(total) < 120                            # instead of 501


def test_sampling_can_be_switched_off():
    t, _ = record(st.long_loop, 120, track_variable_changes=True, var_sample_after=0)
    call, total = history(t, "long_loop", "total")
    assert not call.get("vars_sampled") and len(total) == 120  # 0, then 119 changes (+= 0 is no change)


def test_change_through_alias_caught_by_final_check():
    t, _ = record(st.long_loop, 3, track_variable_changes=True)
    call = next(c for c in t.calls if c["name"] == "long_loop")
    last = [e for e in call["vars"] if e["name"] == "seen"][-1]["value"]
    assert last["len"] == 4  # [0, 1, 2, -1]: the alias append is not lost


@needs_monitoring
def test_threads_are_recorded_under_the_caller():
    t, out = record(st.start_threads)
    assert out == ([0, 1], 25)
    caller = next(c for c in t.calls if c["name"] == "start_threads")
    kids = [t.calls[i] for i in caller["children"]]
    workers = [c for c in kids if c["name"] == "worker"]
    pooled = [c for c in kids if c["name"] == "square"]
    assert len(workers) == 2 and len(pooled) == 2
    assert all(c.get("thread") for c in workers + pooled)
    assert all(t.calls[c["children"][0]]["name"] == "square" for c in workers)
    assert len({c["id"] for c in t.calls}) == len(t.calls)  # ids stay unique


@needs_monitoring
def test_thread_that_outlives_the_recording_stops_recording():
    started, release = threading.Event(), threading.Event()
    t, th = record(st.outlive, started, release)
    n = len(t.calls)
    release.set()
    th.join(5)
    assert len(t.calls) == n  # square(7) ran after stop(): not added


def test_no_recording_no_context_copy():
    th = threading.Thread(target=lambda: None)
    th.start(); th.join()
    assert not getattr(th, "_flowtrack_ctx", False)

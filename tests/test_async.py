"""sys.monitoring backend: asyncio tasks, generators and concurrent recordings."""

import asyncio
import os
import sys

import pytest

from flowtrack import TraceConfig, Tracer

import sample_async as sa

HERE = os.path.dirname(__file__)
pytestmark = pytest.mark.skipif(sys.version_info < (3, 12), reason="needs sys.monitoring")


def cfg(**kw):
    return TraceConfig(include=[HERE], backend="monitoring", **kw)


def names(d, ids):
    return [d["calls"][i]["name"] for i in ids]


async def traced(coro_fn, *args):
    t = Tracer(cfg(), label="async").start()
    try:
        result = await coro_fn(*args)
    finally:
        t.stop()
    return t.to_dict(), result


def test_gathered_tasks_attach_to_the_awaiting_coroutine():
    d, result = asyncio.run(traced(sa.handler, ["a", "bb", "ccc"]))
    assert result == 6
    (handler,) = [c for c in d["calls"] if c["name"] == "handler"]
    assert names(d, handler["children"]) == ["fetch", "fetch", "fetch", "summarize"]
    fetches = [d["calls"][i] for i in handler["children"][:3]]
    assert [dict(f["args"])["name"]["v"] for f in fetches] == ["a", "bb", "ccc"]
    # one record per coroutine, however often it was suspended and resumed
    assert all(f["async"] and f["resumes"] >= 1 and f["ret"]["t"] == "dict" for f in fetches)
    (summ,) = [c for c in d["calls"] if c["name"] == "summarize"]
    assert summ["parent"] == handler["id"]


def test_concurrent_recordings_in_separate_tasks_never_mix():
    async def main():
        return await asyncio.gather(traced(sa.handler, ["x"]), traced(sa.handler, ["yy", "zz"]),
                                    traced(sa.handler, ["q"] * 4))

    results = asyncio.run(main())
    for (d, _), n in zip(results, (1, 2, 4)):
        assert sum(c["name"] == "fetch" for c in d["calls"]) == n
        assert sum(c["name"] == "handler" for c in d["calls"]) == 1


def test_generator_is_one_call_with_its_final_result():
    t = Tracer(cfg(), label="gen").start()
    sa.consume(4)
    t.stop()
    d = t.to_dict()
    (gen,) = [c for c in d["calls"] if c["name"] == "numbers"]
    assert gen["generator"] and gen["resumes"] == 4
    (consume,) = [c for c in d["calls"] if c["name"] == "consume"]
    assert consume["ret"]["items"][-1]["v"] == 9


def test_async_exception():
    async def run():
        t = Tracer(cfg(), label="err").start()
        try:
            await sa.failing()
        except ValueError as exc:
            t.stop()
            t.record_exception(exc)
        return t.to_dict()

    d = asyncio.run(run())
    (f,) = [c for c in d["calls"] if c["name"] == "failing"]
    assert f["exception"]["type"] == "ValueError" and f["exception"]["origin"]
    assert d["exception"]["call"] == f["id"]


def test_library_code_is_not_recorded():
    d, _ = asyncio.run(traced(sa.handler, ["a"]))
    assert all(c["module"].startswith("sample_async") for c in d["calls"][1:])


def test_await_machinery_is_not_reported_as_exceptions():
    d, _ = asyncio.run(traced(sa.handler, ["a", "b"]))
    assert all(not c["handled"] and not c["exception"] for c in d["calls"])


def test_profilers_can_still_run_alongside():
    import cProfile

    asyncio.run(traced(sa.handler, ["a"]))  # claims a sys.monitoring tool id
    prof = cProfile.Profile()
    prof.enable()  # needs PROFILER_ID: must not be taken by flowtrack
    sa.consume(3)
    prof.disable()

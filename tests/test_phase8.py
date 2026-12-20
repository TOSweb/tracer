"""Phase 8: async views (ASGI), Celery tasks, management commands."""

import sqlite3
import sys
import time

import pytest
from asgiref.sync import async_to_sync
from django.core.management import call_command
from django.test import AsyncClient

from flow_explorer import conf
from flowtrack.storage import TraceStore

monitoring_only = pytest.mark.skipif(sys.version_info < (3, 12), reason="async needs sys.monitoring")


@pytest.fixture
def store(settings, tmp_path):
    settings.FLOW_EXPLORER = {**settings.FLOW_EXPLORER, "STORAGE_PATH": str(tmp_path / "t.sqlite3")}
    return conf.store()


@pytest.fixture
def seeded(transactional_db):
    call_command("seed_payroll", stdout=open("/dev/null", "w"))


def detail(store, eid):
    from flowtrack import api

    return api.execution_detail(store, eid)


@monitoring_only
def test_async_view_under_asgi(store, seeded):
    resp = async_to_sync(AsyncClient().get)("/dashboard/")
    assert resp.status_code == 200
    d = detail(store, resp["X-Flow-Explorer-Id"])
    assert d["backend"] == "monitoring" and d["meta"]["request"]["asgi"] is True
    view = next(c for c in d["calls"] if c.get("is_view"))
    assert view["name"] == "dashboard" and view["async"]
    kids = [d["calls"][i] for i in view["children"]]
    assert [k["name"] for k in kids] == ["count_active", "total_payroll", "recent_absences"]
    # SQL runs in Django's worker thread, yet is attributed to the coroutine that awaited it
    for k in kids:
        assert k["queries"], k["name"]
        assert all(d["queries"][i]["line"] for i in k["queries"])


@monitoring_only  # under ASGI, Django runs sync views in a worker thread
def test_sync_view_under_asgi(store, seeded):
    resp = async_to_sync(AsyncClient().get)("/acceptance/")
    d = detail(store, resp["X-Flow-Explorer-Id"])
    view = next(c for c in d["calls"] if c.get("is_view"))
    assert [d["calls"][i]["name"] for i in view["children"]] == [
        "parse_filters", "fetch_department_stats", "format_report"]
    assert len(d["queries"]) == 2


@pytest.fixture
def celery_app():
    from demo.celery import app

    new = dict(broker_url="memory://", broker_transport_options={},
               task_always_eager=False, result_backend=None)
    old = {k: app.conf.get(k) for k in new}
    app.conf.update(new)
    yield app
    app.conf.update(old)


def wait_for(store, **filters):
    for _ in range(100):
        items = store.list(**filters)
        if items:
            return items
        time.sleep(0.05)
    raise AssertionError(f"no execution matching {filters}")


def test_celery_task_is_recorded_and_linked_to_its_request(store, seeded, client, celery_app):
    from celery.contrib.testing.worker import start_worker

    with start_worker(celery_app, pool="solo", perform_ping_check=False, shutdown_timeout=10):
        resp = client.get("/payroll/queue/?period=2026-11")
        req = detail(store, resp["X-Flow-Explorer-Id"])
        sent = [e for e in req["events"] if e["type"] == "task.sent"]
        assert [e["data"]["task"] for e in sent] == ["payroll.tasks.email_payslips",
                                                     "payroll.tasks.export_to_bank"]
        email_id, export_id = (e["data"]["task_id"] for e in sent)
        (email,) = wait_for(store, ref=email_id)
        (export,) = wait_for(store, ref=export_id)

    assert email["kind"] == "task" and email["state"] == "SUCCESS" and email["parent"] == req["id"]
    d = detail(store, email["id"])
    entry = next(c for c in d["calls"] if c.get("is_view"))
    assert entry["name"] == "email_payslips" and entry["queries"]
    assert d["meta"]["task"]["parent"]["call"] == sent[0]["call"]
    assert d["meta"]["task"]["result"]["t"] == "dict"

    assert export["state"] == "FAILURE" and export["error"] == 1
    d = detail(store, export["id"])
    raiser = d["calls"][d["exception"]["call"]]
    assert raiser["name"] == "build_bank_file" and raiser["exception"]["type"] == "ValueError"


def test_task_run_directly_without_a_request(store, seeded):
    from payroll.tasks import email_payslips

    email_payslips.apply(args=["2026-11"])
    (item,) = store.list(kind="task")
    assert item["state"] == "SUCCESS" and item["parent"] is None


def test_eager_task_inside_a_request_is_part_of_that_trace(store, seeded, client, celery_app):
    celery_app.conf.task_always_eager = True
    resp = client.get("/payroll/queue/?period=2026-11")
    d = detail(store, resp["X-Flow-Explorer-Id"])
    assert any(c["name"] == "email_payslips" for c in d["calls"])
    assert not store.list(kind="task")


def test_management_command_recording(store, seeded):
    call_command("flow_trace", "seed_payroll", stdout=open("/dev/null", "w"),
                 stderr=open("/dev/null", "w"))
    (item,) = store.list(kind="command")
    d = detail(store, item["id"])
    assert item["label"] == "manage.py seed_payroll"
    assert any(c["name"] == "handle" for c in d["calls"])
    assert len(d["queries"]) > 10 and any(e["type"] == "model.create" for e in d["events"])


def test_old_trace_databases_are_upgraded(tmp_path):
    path = tmp_path / "old.sqlite3"
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE executions (id TEXT PRIMARY KEY, kind TEXT NOT NULL, label TEXT NOT NULL, "
              "method TEXT, path TEXT, status INTEGER, error INTEGER NOT NULL DEFAULT 0, "
              "started_at TEXT NOT NULL, duration_ms REAL, n_calls INTEGER, n_queries INTEGER, "
              "data BLOB NOT NULL)")
    c.commit()
    c.close()
    TraceStore(str(path))
    cols = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(executions)")}
    assert {"ref", "parent", "state"} <= cols


def test_python_version_check():
    from flow_explorer.checks import python_version_warnings

    assert python_version_warnings((3, 12, 0)) == []
    (w,) = python_version_warnings((3, 11, 9))
    assert w.id == "flow_explorer.W001" and "3.12" in w.msg and "uv python install" in w.hint

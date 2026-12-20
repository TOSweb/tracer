"""The acceptance test from the specification, run against the demo project."""

import pytest
from django.core.management import call_command

from flow_explorer import conf


@pytest.fixture
def store(settings, tmp_path):
    settings.FLOW_EXPLORER = {**settings.FLOW_EXPLORER, "STORAGE_PATH": str(tmp_path / "t.sqlite3")}
    return conf.store()


@pytest.fixture
def seeded(db):
    call_command("seed_payroll", stdout=open("/dev/null", "w"))


def fetch(client, url):
    resp = client.get(url)
    eid = resp["X-Flow-Explorer-Id"]
    detail = client.get(f"/__flow__/api/executions/{eid}").json()
    return resp, detail


def test_acceptance_criteria(client, store, seeded):
    resp, d = fetch(client, "/acceptance/")
    assert resp.status_code == 200
    calls = d["calls"]
    view = next(c for c in calls if c.get("is_view"))
    # 1. all three functions, in execution order
    names = [calls[i]["name"] for i in view["children"]]
    assert names == ["parse_filters", "fetch_department_stats", "format_report"]
    first, second, third = (calls[i] for i in view["children"])
    # 2. the second function's arguments and local variables
    assert dict(second["args"])["filters"]["entries"]
    assert {"departments", "stats", "largest"} <= {k for k, _ in second["locals"]}
    # 3. its SQL queries (and the rows they returned), attributed to it and to a line
    qs = [d["queries"][i] for i in second["queries"]]
    assert len(qs) == 2 and all(q["line"] for q in qs)
    assert qs[0]["columns"] and qs[0]["rows"]
    assert not first["queries"] and not third["queries"]
    # 4. its return value
    assert second["ret"]["t"] == "dict"
    # 5. that returned data followed into the third function
    assert {"from": second["id"], "to": third["id"], "arg": "stats", "path": ""} in d["flows"]
    assert dict(third["args"])["stats"]["origin"]["call"] == second["id"]
    # 6. the code that ran is available for the in-graph code view
    src = d["sources"][second["key"]]
    assert "def fetch_department_stats" in src["code"] and src["html"]


def test_model_events_and_n_plus_one(client, store, seeded):
    _, d = fetch(client, "/payroll/run/?period=2026-11")
    kinds = {e["type"] for e in d["events"]}
    assert "model.create" in kinds
    _, d = fetch(client, "/departments/")
    assert len(d["queries"]) == 4  # 1 + one per department


def test_exception_is_located(client, store, seeded):
    client.raise_request_exception = False
    resp, d = fetch(client, "/payroll/broken/?period=2026-11")
    assert resp.status_code == 500
    raiser = d["calls"][d["exception"]["call"]]
    assert raiser["name"] == "average_hours_per_day"
    assert raiser["exception"]["origin"] and raiser["ret"] is None
    view = next(c for c in d["calls"] if c.get("is_view"))
    assert view["exception"] is not None


def test_no_recording_without_debug(client, store, seeded, settings):
    settings.DEBUG = False
    resp = client.get("/acceptance/")
    assert "X-Flow-Explorer-Id" not in resp
    assert client.get("/__flow__/").status_code == 404


def test_explorer_ui_and_list(client, store, seeded):
    client.get("/acceptance/")
    assert client.get("/__flow__/").status_code == 200
    assert client.get("/__flow__/static/app.js").status_code == 200
    items = client.get("/__flow__/api/executions").json()["executions"]
    assert items and items[0]["label"] == "GET /acceptance/"
    # the explorer's own requests are never recorded
    assert all(not i["label"].startswith("GET /__flow__") for i in items)


def test_step_by_step_switch_from_the_ui(client, store, seeded, settings):
    settings.FLOW_EXPLORER = {**settings.FLOW_EXPLORER, "TRACK_VARIABLE_CHANGES": False}
    name = "payroll.services.calculate_salary"

    # plain form posts (what another website could send) are refused
    assert client.post("/__flow__/api/watch", {"name": name, "on": "1"}).status_code == 404
    assert client.post("/__flow__/api/clear").status_code == 404

    _, before = fetch(client, "/payroll/run/?period=2026-11")
    assert not any(c["vars"] for c in before["calls"] if c["qualname"] == "calculate_salary")

    r = client.post("/__flow__/api/watch", {"name": name, "on": True}, content_type="application/json")
    assert r.json() == {"watched": [name]}

    _, after = fetch(client, "/payroll/run/?period=2026-11")
    assert after["watched"] == [name]
    calls = [c for c in after["calls"] if c["qualname"] == "calculate_salary"]
    assert calls and all(c["vars"] for c in calls)
    assert not any(c["vars"] for c in after["calls"] if c["qualname"] == "run_payroll")

    client.post("/__flow__/api/watch", {"name": name, "on": False}, content_type="application/json")
    _, again = fetch(client, "/payroll/run/?period=2026-11")
    assert not any(c["vars"] for c in again["calls"] if c["qualname"] == "calculate_salary")

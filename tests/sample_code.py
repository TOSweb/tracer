"""Plain Python functions traced by test_tracer.py."""


def load(n):
    return [{"id": i, "value": i * 10} for i in range(n)]


def enrich(rows, factor):
    total = 0
    for row in rows:
        row["scaled"] = row["value"] * factor
        total += row["scaled"]
    return {"rows": rows, "total": total}


def report(data):
    return f"{len(data['rows'])} rows, total {data['total']}"


def pipeline(n):
    rows = load(n)
    data = enrich(rows, 2)
    return report(data)


def explode(items):
    return [1 / x for x in items]


def guarded(items):
    try:
        return explode(items)
    except ZeroDivisionError:
        return []


def login(username, password):
    token = "abc123"
    return {"user": username, "ok": bool(password and token)}


def explode_lazily(items):
    return sum(1 / x for x in items)

"""Micro-benchmark: loop-heavy code with step-by-step history on.

    python benchmarks/loops.py
"""
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from flowtrack import TraceConfig, Tracer  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def make_rows(n):
    return [{"id": i, "price": i * 1.5, "qty": i % 7, "tags": ["a", "b"]} for i in range(n)]


def invoice(rows):
    total = 0.0
    lines = []
    for row in rows:
        amount = row["price"] * row["qty"]
        if amount > 100:
            amount = amount * 0.9
        lines.append({"id": row["id"], "amount": amount})
        total += amount
    return {"lines": lines, "total": round(total, 2)}


def work():
    return invoice(make_rows(2000))


def bench(track, repeat=5):
    times = []
    for _ in range(repeat):
        cfg = TraceConfig(include=[HERE], track_variable_changes=track, backend="monitoring")
        t = Tracer(cfg).start()
        t0 = time.perf_counter()
        work()
        times.append((time.perf_counter() - t0) * 1000)
        t.stop()
    return statistics.median(times), t


if __name__ == "__main__":
    t0 = time.perf_counter(); work(); base = (time.perf_counter() - t0) * 1000
    plain, _ = bench(False)
    hist, t = bench(True)
    inv = next(c for c in t.calls if c["name"] == "invoice")
    print(f"not recorded            {base:8.1f} ms")
    print(f"recorded                {plain:8.1f} ms  ({plain / base:.0f}x)")
    print(f"recorded + history      {hist:8.1f} ms  ({hist / base:.0f}x)   "
          f"{len(inv['vars'])} changes kept{' (sampled)' if inv.get('vars_sampled') else ''}")

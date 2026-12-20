"""Benchmark the demo's /payroll/run/ page: python benchmarks/django_page.py"""
import os
import statistics
import sys
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path[:0] = [os.path.join(ROOT, "example"), os.path.join(ROOT, "src")]
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "demo.settings")
import django  # noqa: E402

django.setup()
from django.conf import settings  # noqa: E402
from django.test import Client  # noqa: E402
from django.test.utils import override_settings  # noqa: E402

URL = "/payroll/run/?period=2026-11"


def run(fe, n=15):
    with override_settings(FLOW_EXPLORER={**settings.FLOW_EXPLORER, **fe}):
        c = Client()
        c.get(URL)
        times = []
        for _ in range(n):
            t = time.perf_counter()
            c.get(URL)
            times.append((time.perf_counter() - t) * 1000)
    return statistics.median(times)


if __name__ == "__main__":
    base = run({"ENABLED": False})
    for label, fe in [("monitoring", {"BACKEND": "monitoring", "TRACK_VARIABLE_CHANGES": []}),
                      ("monitoring + history", {"BACKEND": "monitoring"}),
                      ("settrace", {"BACKEND": "settrace", "TRACK_VARIABLE_CHANGES": []}),
                      ("settrace + history", {"BACKEND": "settrace"})]:
        ms = run(fe)
        print(f"{label:24} {ms:7.1f} ms  {ms / base:4.1f}x")
    print(f"{'not recorded':24} {base:7.1f} ms")

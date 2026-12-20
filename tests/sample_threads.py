import threading
from concurrent.futures import ThreadPoolExecutor


def square(n):
    return n * n


def worker(results, n):
    results.append(square(n))


def start_threads():
    results = []
    threads = [threading.Thread(target=worker, args=(results, i)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    with ThreadPoolExecutor(max_workers=2) as pool:
        total = sum(pool.map(square, [3, 4]))
    return sorted(results), total


def long_loop(n):
    total = 0
    seen = []
    for i in range(n):
        total += i
        seen.append(i)
    alias = seen
    alias.append(-1)
    return total


def outlive(started, release):
    def late():
        started.set()
        release.wait(5)
        square(7)

    t = threading.Thread(target=late)
    t.start()
    started.wait(5)
    return t

import asyncio


async def fetch(name, delay):
    await asyncio.sleep(delay)
    return {"name": name, "size": len(name)}


async def handler(names):
    results = await asyncio.gather(*(fetch(n, 0.01 * (i + 1)) for i, n in enumerate(names)))
    return summarize(results)


def summarize(results):
    return sum(r["size"] for r in results)


def numbers(n):
    for i in range(n):
        yield i * i


def consume(n):
    return [x for x in numbers(n)]


async def failing():
    await asyncio.sleep(0)
    raise ValueError("bad input")

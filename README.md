# Django Flow Explorer: see how your Django code runs

[![PyPI](https://img.shields.io/pypi/v/django-flow-explorer.svg)](https://pypi.org/project/django-flow-explorer/)
[![Python](https://img.shields.io/pypi/pyversions/django-flow-explorer.svg)](https://pypi.org/project/django-flow-explorer/)
[![Django](https://img.shields.io/badge/Django-4.2%2B-0C4B33.svg)](https://www.djangoproject.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/TOSweb/tracer/blob/main/LICENSE)

**Django Flow Explorer is a visual debugging and learning tool for Django.** Open a page in your
app, then watch the whole request as an interactive **call graph**: every function that ran,
its **full source code with the values each line produced**, the **SQL queries** (and the rows
they returned), **async views**, **Celery tasks**, threads and exceptions. No `print()`
statements, no breakpoints, no changes to your code.

![Django Flow Explorer: interactive call graph of a Django request, with a function's source code, variable values, SQL queries and data flow](https://raw.githubusercontent.com/TOSweb/tracer/main/docs/screenshot.jpg)

```bash
pip install "django-flow-explorer[django]"
```

Add `"flow_explorer"` to `INSTALLED_APPS`, its middleware and URLs ([setup](#add-it-to-your-project)),
run your server, and open **`/__flow__/`**.

### Why use it?

- **Understand an unfamiliar Django codebase** by following one real request from view to
  database and back.
- **Find N+1 queries and slow functions.** Every query is tied to the function and line that ran it.
- **Teach and learn Django.** Labels use plain words with the technical term in brackets,
  e.g. *Inputs (arguments)*, *Output (return value)*, *Database (SQL)*.
- **Debug async views, Celery tasks and threads**, which are hard to follow with a normal debugger.
- **Stay in one window.** Each function box opens to show its code, so you don't switch to your editor.

A profiler tells you where time goes. Django Debug Toolbar shows you what a page did overall.
Flow Explorer shows **what executed, in what order, with which values, and how data travelled
between functions**.

## Features

- **Execution graph.** Every function call is a node, in execution order. Repeated calls
  (for example, a loop calling `calculate(employee)` 148 times) collapse into a single node
  with an instance stepper.
- **Code in the graph.** Press `{ }` on any function box (or `C`) to expand the function's full source
  inside the flow chart, annotated with what actually happened:
  - executed lines highlighted and lines that never ran dimmed, with hit counts for loops;
  - variable values printed next to the lines that assigned them;
  - `SQL ×n` markers on the lines that queried the database;
  - `→ child()` call sites you can click to jump to the callee;
  - the exact line that raised.

  You never have to switch to your editor to see what a node did.
- **Data flow.** Dashed edges show when a function receives an object that another function
  returned. Every value carries a `← producer()` link back to where it came from.
- **Details tab.** Shows inputs (arguments), output (return value), variables (locals), duration and self time, the
  caller, and the functions it called. A badge marks arguments the function mutated.
- **Values tab.** Expandable trees for dicts, lists, objects and model instances; a table
  view for lists of rows; and line-by-line **variable history**.
- **Database (SQL) tab.** For each query: the SQL, its parameters, duration, the **rows it returned**, and the
  function and line that issued it. Repeated queries and possible N+1 patterns are flagged.
- **History.** Every request is stored, so you can pick any previous execution and inspect it.
  This replays the recording; nothing is re-executed.
- **Exceptions.** Shows the function and line that raised, its local variables at that moment,
  and the propagation path.
- **Async views (ASGI).** Coroutines gathered with `asyncio.gather` show up as children of the
  coroutine that awaited them. Each coroutine gets one node, however often it was suspended. SQL
  that Django runs on a worker thread is still attributed to the coroutine and line that awaited it.
- **Celery tasks.** Each task run is recorded as its own execution with its arguments, result,
  state and retries. It is linked both ways to the request that queued it: the request's code
  shows a `⇢ task` marker on the `.delay()` line, and the task shows "queued by …".
- **Management commands.** Use `python manage.py flow_trace <command> [args]`.

## Made for learning

The look is bright and friendly (light by default; the moon button switches to dark).
Every label is written in plain words with the technical term in brackets, so students learn
the vocabulary as they go: *Inputs (arguments)*, *Output (return value)*, *Own time (self time)*,
*Data paths (data flow)*, *Database (SQL)*. The **?** button in the chart toolbar explains the
chart and its keyboard shortcuts.

## Install Python 3.12 or newer

Everything works on Python 3.10+, but **recording async code needs Python 3.12+** (it uses
`sys.monitoring`). Check what you have with `python3 --version`.

The easiest way on any system is [uv](https://docs.astral.sh/uv/). It installs Python without
touching your system Python:

```bash
# 1. install uv (once)
curl -LsSf https://astral.sh/uv/install.sh | sh                       # Linux / macOS
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"   # Windows

# 2. install Python and make a virtualenv (venv) that uses it
uv python install 3.13
uv venv --python 3.13 .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
```

Other ways:

| System | Command |
|---|---|
| Ubuntu 24.04+ / Debian 13+ | `sudo apt install python3 python3-venv` (already 3.12+) |
| Older Ubuntu | `sudo add-apt-repository ppa:deadsnakes/ppa && sudo apt install python3.13 python3.13-venv` |
| macOS (Homebrew) | `brew install python@3.13` |
| Windows | `winget install Python.Python.3.13`, or the installer from python.org |

Then recreate your virtualenv with the new Python (an old `.venv` keeps its old Python).
`python manage.py check` warns (`flow_explorer.W001`) if your Python is too old for async.

## Quick start (demo project)

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
cd example
python manage.py migrate && python manage.py seed_payroll
python manage.py runserver                     # or: uvicorn demo.asgi:application
celery -A demo worker -P solo -l info          # optional, in a second terminal
```

The demo's Celery app uses kombu's filesystem broker, so you don't need Redis or RabbitMQ.

Open <http://127.0.0.1:8000/> and click a few demo requests, then open
<http://127.0.0.1:8000/__flow__/>.

## Add it to your project

```bash
pip install "django-flow-explorer[django]"
```

```python
INSTALLED_APPS = [..., "flow_explorer"]

MIDDLEWARE = [
    "flow_explorer.middleware.FlowExplorerMiddleware",  # near the top
    ...,
]

# urls.py
urlpatterns += [path("__flow__/", include("flow_explorer.urls"))]

FLOW_EXPLORER = {
    "ENABLED": True,
    "CAPTURE_FUNCTIONS": True,
    "CAPTURE_SQL": True,
    "CAPTURE_ARGUMENTS": True,
    "CAPTURE_RETURN_VALUES": True,
    "CAPTURE_LOCALS": True,
    "TRACK_VARIABLE_CHANGES": ["myapp.services.*"],  # line-by-line history: opt in per function
}
```

Every recorded response carries an `X-Flow-Explorer-Id` header. Open
`/__flow__/#/<id>` to go straight to that execution.

### All settings

| Setting | Default | Meaning |
|---|---|---|
| `ENABLED` | `True` | Master switch |
| `REQUIRE_DEBUG` | `True` | Record and serve the UI only when `DEBUG = True` |
| `CAPTURE_FUNCTIONS` / `ARGUMENTS` / `RETURN_VALUES` / `LOCALS` | `True` | What to capture per call |
| `CAPTURE_LINES` | `True` | Which lines executed (cheap); powers the code view |
| `TRACK_VARIABLE_CHANGES` | `False` | `True`, `False` or fnmatch patterns on `module.qualname` |
| `CAPTURE_SQL` / `CAPTURE_SQL_ROWS` / `SQL_MAX_ROWS` | `True` / `True` / `50` | Queries and returned rows |
| `CAPTURE_MODEL_EVENTS` | `True` | Model create, update and delete events |
| `CAPTURE_TASKS` | `True` | Record Celery tasks as their own executions (when Celery is installed) |
| `BACKEND` | `"auto"` | `"monitoring"` (`sys.monitoring`, Python 3.12+), `"settrace"`, or `"auto"` |
| `INCLUDE` | `[BASE_DIR]` | Source roots to trace (site-packages and the stdlib are never traced) |
| `EXCLUDE` | migrations, settings, manage | fnmatch patterns on module names and paths |
| `IGNORE_PATHS` | `["/favicon.ico"]` | URL prefixes never recorded (static, media and the explorer itself are always ignored) |
| `STORAGE_PATH` | `BASE_DIR/.flow_explorer/traces.sqlite3` | Trace database |
| `MAX_EXECUTIONS` | `200` | How many executions to keep |
| `MAX_CALLS` / `MAX_DEPTH` / `MAX_ITEMS` / `MAX_STRING` / `MAX_VAR_EVENTS` | 5000 / 4 / 50 / 300 / 500 | Size limits |
| `REDACT` | password, secret, token, key, cookie, … | Regex on names whose values are never stored |

## Without Django

The tracing engine (`flowtrack`) has no framework dependency.

```python
import flowtrack

with flowtrack.trace("nightly payroll", track_variable_changes=True):
    run_payroll()

@flowtrack.traced
def main(): ...
```

```bash
flowtrack run my_script.py --track-vars     # record a script
flowtrack serve                              # explorer at http://127.0.0.1:8765
```

Celery without Django:

```python
from flowtrack import TraceConfig
from flowtrack.integrations import celery as flow_celery

flow_celery.install(config=TraceConfig(include=["/srv/app"]), db="/srv/app/.flowtrack/traces.sqlite3")
```

In a Django project this happens automatically. The worker writes to the same trace database
as the web process, so both must be able to reach `STORAGE_PATH`.

## Architecture

```
src/flowtrack/          framework independent
  tracer.py             recording model + two backends: sys.monitoring (3.12+, ContextVar
                        dispatch: threads and asyncio tasks) and sys.settrace (fallback)
  integrations/celery.py  task runs as executions, linked to their publisher
  serializer.py         bounded, side-effect-free serialization + redaction
  source.py             source snapshots, statement spans, syntax highlighting
  storage.py            SQLite store (stdlib sqlite3, so it is invisible to the app)
  api.py / server.py    Trace Data API + standalone server
  ui/                   the explorer (vanilla JS, no build step, no CDN)
src/flow_explorer/      Django adapter
  middleware.py         one trace per request (WSGI and ASGI), view detection, exceptions
  sql.py                permanent per-connection SQL capture + returned-row recorder
  management/commands/flow_trace.py   record any management command
  serializers.py        Model / QuerySet / request / lazy-object serializers
  signals.py            model save/delete events
```

### Design decisions

- **The engine is independent of Django.** Function execution is a Python concern; Django is one
  adapter. Flask and FastAPI adapters only need a "start/stop a `Tracer` per request" hook.
- **Concurrent requests are never mixed.** The active recording is held in a `ContextVar`.
  Each thread and each asyncio task sees only its own recording, and the variable follows a
  request into the worker threads Django uses for sync code under ASGI. `sys.monitoring` events
  are routed through it, so concurrent async requests are kept apart too. That's something
  `sys.settrace` can't do, because it works per thread. (Verified with 12 concurrent requests
  under uvicorn.)
- **Library code is switched off.** With `sys.monitoring`, the first event from the stdlib,
  site-packages or this tool returns `DISABLE`, so that code location never calls back again.
  The tracer takes an unreserved tool id, so coverage.py, debuggers and cProfile keep working.
- **SQL capture is permanent and context-aware.** A wrapper is attached to every database
  connection when it is created, and it does nothing unless a recording is active. That's what
  makes SQL from ASGI worker threads and Celery workers visible.
- **Recording never changes the program's behaviour.** The serializer never calls
  `repr()`/`str()` or properties on your objects. It never evaluates a lazy `QuerySet`
  (unevaluated ones are shown with their SQL) and never resolves `request.user`. Returned SQL
  rows are recorded as Django fetches them, with no extra fetches.
- **No retained references.** Values are serialized immediately. The identity map used for
  data-flow provenance lives only for the duration of the request.
- **Data flow is identity based.** When a function returns an object (or a container of them)
  and that same object is later passed as an argument, an edge is recorded.
- **Sources are snapshotted** at record time, so an old execution still shows the code that
  ran, even after you edit the file.
- **The graph is a custom HTML/SVG tree layout rather than Cytoscape.js.** Canvas-drawn nodes
  can't hold expandable, scrollable, syntax-highlighted source code, and code inside the graph
  is the whole point. A call trace is a tree, so a tidy tree layout plus data-flow overlay
  edges fits it naturally.

### Overhead

Run `python benchmarks/django_page.py` and `python benchmarks/loops.py` to measure on your
machine. Median of the demo's `/payroll/run/` request (38 calls, 35 queries) on Python 3.14:

| | time | vs. not recorded |
|---|---|---|
| not recorded | 15 ms | 1.0× |
| `sys.monitoring` | 52 ms | 3.5× |
| `sys.monitoring` + step-by-step history for every payroll function | 103 ms | 6.9× |
| `sys.settrace` | 65 ms | 4.3× |
| `sys.settrace` + step-by-step history | 137 ms | 9.1× |

Step-by-step history (variable changes per line) used to be the expensive part: on a
2000-pass loop it made the code **417×** slower; it is now **22×** (`benchmarks/loops.py`).
Three things keep it cheap:

1. **Only the variables a line can touch are checked.** Bytecode tells which locals each line
   reads or writes; after a line runs, only those are compared (not every local).
2. **Long loops are sampled.** After 50 passes over a line, only every 10th pass is kept, plus
   the last value (`var_sample_after`, `var_sample_every`; 0 keeps every pass). The UI says
   "long loop: some passes skipped (sampled)".
3. **Snapshots are previews**: 10 items per list/dict (`var_preview_items`); the Details tab
   still shows the full value.

You can also leave `TRACK_VARIABLE_CHANGES` off and switch it on **per function from the UI**:
open a function's code and press **Record step by step (history)**. The choice is saved in the
recordings database and applies from the next run (requests, Celery tasks and `flowtrack run`).

### Threads

Threads started during a recording (`threading.Thread`, `ThreadPoolExecutor`) are recorded too.
Their calls appear under the function that started them, tagged **side job (thread)**. Try the
demo's `/payroll/parallel/` page. A thread that keeps running after the request has finished
stops recording at that point.

### Known limits

- Async recording and thread following need Python 3.12+ (`sys.monitoring`). On 3.10/3.11 the
  `settrace` backend records the starting thread's synchronous code only. That also means a sync
  view served by an ASGI server (uvicorn, daphne) isn't recorded there, because Django runs it in
  a worker thread; `runserver`/WSGI is fine;
  `manage.py check` warns about this (`flow_explorer.W001`).
- With the `settrace` backend, a debugger or coverage tool that already owns `sys.settrace`
  disables function capture (with a warning). The `sys.monitoring` backend coexists with them.
- Step-by-step history checks the variables a line mentions. A change made through another name
  for the same object (`alias = items; alias.append(x)`) is seen when `items` is next used on a
  line, and always at the end of the function.
- Durations include recording overhead. For coroutines they are wall time, including time spent
  suspended. Use them to compare calls within one trace, not as benchmarks.

## Tests

```bash
pytest
```

`tests/test_django_acceptance.py::test_acceptance_criteria` is the specification's acceptance
test. A view calls three functions, and SQL runs in the second. The test checks: the three
calls in order; the second call's arguments, locals, SQL (with line numbers and returned
rows) and return value; that return value flowing into the third call; and that the second
call's source is available for the in-graph code view.

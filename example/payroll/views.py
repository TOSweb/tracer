import asyncio

from django.http import HttpResponse, JsonResponse

from . import services
from .models import Attendance, Department, Employee

HOME = """<!doctype html><meta charset="utf-8"><title>Flow Explorer demo</title>
<style>body{font:15px/1.6 system-ui;max-width:640px;margin:48px auto;padding:0 16px}
code{background:#eee;padding:2px 5px;border-radius:4px}</style>
<h1>Flow Explorer demo</h1>
<p>Each request below is recorded. Open the explorer afterwards:
<a href="/__flow__/"><b>/__flow__/</b></a></p>
<ul>
<li><a href="/acceptance/">/acceptance/</a>: a view that calls three functions; SQL runs in the second</li>
<li><a href="/payroll/run/?period=2026-11">/payroll/run/?period=2026-11</a>: the full payroll run</li>
<li><a href="/departments/">/departments/</a>: an N+1 query pattern</li>
<li><a href="/payroll/queue/?period=2026-11">/payroll/queue/</a>: runs payroll, then queues a Celery task
(start a worker: <code>celery -A demo worker -P solo</code>)</li>
<li><a href="/dashboard/">/dashboard/</a>: an async view gathering three coroutines</li>
<li><a href="/payroll/parallel/?period=2026-11">/payroll/parallel/</a>: salaries worked out in a thread pool</li>
<li><a href="/payroll/broken/?period=2026-11">/payroll/broken/</a>: crashes on an employee with zero paid days</li>
</ul>"""


def home(request):
    return HttpResponse(HOME)


def acceptance(request):
    filters = services.parse_filters(request.GET)
    stats = services.fetch_department_stats(filters)
    report = services.format_report(stats)
    return JsonResponse(report)


def payroll_run(request):
    return JsonResponse(services.run_payroll(request.GET.get("period", "2026-11")))


def payroll_parallel(request):
    return JsonResponse(services.preview_payroll_in_parallel(request.GET.get("period", "2026-11")))


def payroll_broken(request):
    period = request.GET.get("period", "2026-11")
    employees = services.get_employees()
    summaries = services.get_attendance_summary(employees, period)
    return JsonResponse({"avg": [str(x) for x in services.average_hours_per_day(summaries)]})


def departments(request):
    data = []
    for dept in Department.objects.all():
        data.append({"name": dept.name, "people": [e.name for e in dept.employees.all()]})
    return JsonResponse({"departments": data})


def payroll_queue(request):
    from .tasks import email_payslips, export_to_bank

    period = request.GET.get("period", "2026-11")
    summary = services.run_payroll(period)
    email = email_payslips.delay(period)
    export = export_to_bank.delay("1999-01")  # fails in the worker: nothing to export
    return JsonResponse({**summary, "queued": [email.id, export.id]})


async def dashboard(request):
    headcount, payroll, absences = await asyncio.gather(
        count_active(), total_payroll(), recent_absences()
    )
    return JsonResponse({"headcount": headcount, "payroll": payroll, "absences": absences})


async def count_active():
    return await Employee.objects.filter(is_active=True).acount()


async def total_payroll():
    total = 0
    async for employee in Employee.objects.filter(is_active=True):
        total += employee.monthly_salary
    return str(total)


async def recent_absences():
    await asyncio.sleep(0.01)
    rows = Attendance.objects.filter(status=Attendance.ABSENT).values("employee__name")
    return [r["employee__name"] async for r in rows[:5]]

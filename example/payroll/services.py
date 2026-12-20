"""Ordinary business logic: nothing here knows it is being traced."""

from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count, Q, Sum

from .models import Attendance, Department, Employee, Payslip

TAX_BANDS = [(Decimal("50000"), Decimal("0.10")), (Decimal("100000"), Decimal("0.20"))]
TOP_RATE = Decimal("0.30")
CENT = Decimal("0.01")


def run_payroll(period):
    employees = get_employees()
    summaries = get_attendance_summary(employees, period)
    salaries = [calculate_salary(summary) for summary in summaries]
    payslips = generate_payslips(salaries, period)
    total = sum(p.net for p in payslips)
    return {"period": period, "employees": len(employees), "total_net": str(total)}


def preview_payroll_in_parallel(period, workers=4):
    """Same maths as run_payroll, but salaries are worked out in a thread pool."""
    from concurrent.futures import ThreadPoolExecutor

    employees = get_employees()
    summaries = get_attendance_summary(employees, period)  # database work stays here
    with ThreadPoolExecutor(max_workers=workers) as pool:
        salaries = list(pool.map(calculate_salary, summaries))
    total = sum(s["net"] for s in salaries)
    return {"period": period, "employees": len(salaries), "total_net": str(total)}


def get_employees():
    return list(Employee.objects.filter(is_active=True).select_related("department"))


def get_attendance_summary(employees, period):
    year, month = (int(x) for x in period.split("-"))
    rows = (
        Attendance.objects.filter(employee__in=employees, date__year=year, date__month=month)
        .values("employee_id")
        .annotate(
            present=Count("id", filter=Q(status=Attendance.PRESENT)),
            leave=Count("id", filter=Q(status=Attendance.LEAVE)),
            hours=Sum("hours"),
        )
    )
    by_employee = {row["employee_id"]: row for row in rows}
    summaries = []
    for employee in employees:
        summaries.append(calculate_for_employee(employee, by_employee.get(employee.id)))
    return summaries


def calculate_for_employee(employee, row, working_days=21):
    present = row["present"] if row else 0
    leave = row["leave"] if row else 0
    paid_days = min(present + leave, working_days)
    return {
        "employee": employee,
        "paid_days": paid_days,
        "working_days": working_days,
        "hours": row["hours"] if row else Decimal("0"),
    }


def calculate_salary(summary):
    employee = summary["employee"]
    ratio = Decimal(summary["paid_days"]) / Decimal(summary["working_days"])
    gross = (employee.monthly_salary * ratio).quantize(CENT, ROUND_HALF_UP)
    tax = apply_tax(gross)
    return {"employee": employee, "gross": gross, "tax": tax, "net": gross - tax}


def apply_tax(gross):
    annual = gross * 12
    for limit, rate in TAX_BANDS:
        if annual <= limit:
            return (gross * rate).quantize(CENT, ROUND_HALF_UP)
    return (gross * TOP_RATE).quantize(CENT, ROUND_HALF_UP)


def generate_payslips(salaries, period):
    payslips = []
    for s in salaries:
        payslip, _ = Payslip.objects.update_or_create(
            employee=s["employee"], period=period,
            defaults={"gross": s["gross"], "tax": s["tax"], "net": s["net"]},
        )
        payslips.append(payslip)
    return payslips


# -- the exact scenario from the acceptance criteria ---------------------------

def parse_filters(params):
    min_size = int(params.get("min_size", 1))
    return {"min_size": min_size, "active_only": params.get("all") != "1"}


def fetch_department_stats(filters):
    departments = Department.objects.annotate(
        headcount=Count("employees", filter=Q(employees__is_active=filters["active_only"])),
        payroll=Sum("employees__monthly_salary"),
    ).order_by("name")
    stats = []
    for dept in departments:
        if dept.headcount >= filters["min_size"]:
            stats.append({"department": dept.name, "headcount": dept.headcount,
                          "payroll": dept.payroll or Decimal("0")})
    largest = Employee.objects.order_by("-monthly_salary").first()
    return {"departments": stats, "top_earner": largest}


def format_report(stats):
    lines = []
    for row in stats["departments"]:
        avg = (row["payroll"] / row["headcount"]).quantize(CENT) if row["headcount"] else 0
        lines.append({"name": row["department"], "people": row["headcount"],
                      "average_salary": str(avg)})
    top = stats["top_earner"]
    return {"departments": lines, "top_earner": top.name if top else None}


# -- a bug to inspect -----------------------------------------------------------

def average_hours_per_day(summaries):
    return [s["hours"] / s["paid_days"] for s in summaries]  # fails for zero paid days

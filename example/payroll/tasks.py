from celery import shared_task

from .models import Payslip


@shared_task
def email_payslips(period):
    payslips = list(Payslip.objects.filter(period=period).select_related("employee"))
    messages = [render_payslip_email(p) for p in payslips]
    delivered = deliver(messages)
    return {"period": period, "sent": delivered}


def render_payslip_email(payslip):
    return {
        "to": payslip.employee.email,
        "subject": f"Your payslip for {payslip.period}",
        "body": f"Net pay: {payslip.net}",
    }


def deliver(messages):
    return len([m for m in messages if m["to"]])


@shared_task
def export_to_bank(period):
    rows = list(Payslip.objects.filter(period=period).values_list("employee__name", "net"))
    return build_bank_file(rows)


def build_bank_file(rows):
    lines = [f"{name};{net}" for name, net in rows]
    if not lines:
        raise ValueError("nothing to export: run payroll for this period first")
    return "\n".join(lines)

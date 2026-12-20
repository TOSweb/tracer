import datetime
import random
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from payroll.models import Attendance, Department, Employee, Payslip

NAMES = ["Asha Rao", "Ben Okafor", "Chen Wei", "Divya Nair", "Elena Petrova", "Farid Haddad",
         "Grace Kim", "Hiro Tanaka", "Ines Silva", "Jonas Berg", "Kavya Iyer", "Luis Ortega"]


class Command(BaseCommand):
    help = "Create demo departments, employees and November 2026 attendance."

    @transaction.atomic
    def handle(self, *args, **opts):
        rng = random.Random(7)
        Payslip.objects.all().delete()
        Attendance.objects.all().delete()
        Employee.objects.all().delete()
        Department.objects.all().delete()
        depts = [Department.objects.create(name=n) for n in ("Engineering", "Finance", "Operations")]
        employees = []
        for i, name in enumerate(NAMES):
            employees.append(Employee.objects.create(
                name=name, email=name.lower().replace(" ", ".") + "@example.com",
                department=depts[i % 3], monthly_salary=Decimal(rng.randrange(3500, 12000, 250)),
                is_active=i != 11))
        rows = []
        day = datetime.date(2026, 11, 1)
        while day.month == 11:
            if day.weekday() < 5:
                for e in employees:
                    if e.name == "Luis Ortega" or (e.name == "Kavya Iyer"):
                        continue  # no attendance: exercises the zero-days paths
                    status = rng.choices(["present", "leave", "absent"], [90, 6, 4])[0]
                    rows.append(Attendance(employee=e, date=day, status=status,
                                           hours=Decimal("8") if status == "present" else 0))
            day += datetime.timedelta(days=1)
        Attendance.objects.bulk_create(rows)
        self.stdout.write(self.style.SUCCESS(
            f"Seeded {len(depts)} departments, {len(employees)} employees, {len(rows)} attendance rows"))

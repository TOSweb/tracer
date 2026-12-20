from django.urls import include, path

from payroll import views

urlpatterns = [
    path("", views.home),
    path("acceptance/", views.acceptance),
    path("payroll/run/", views.payroll_run),
    path("payroll/broken/", views.payroll_broken),
    path("payroll/parallel/", views.payroll_parallel),
    path("departments/", views.departments),
    path("payroll/queue/", views.payroll_queue),
    path("dashboard/", views.dashboard),
    path("__flow__/", include("flow_explorer.urls")),
]

from django.urls import path

from . import views

app_name = "flow_explorer"

urlpatterns = [
    path("", views.index, name="index"),
    path("static/<str:name>", views.asset, name="asset"),
    path("api/executions", views.executions, name="executions"),
    path("api/executions/<str:exec_id>", views.execution, name="execution"),
    path("api/clear", views.clear, name="clear"),
    path("api/watch", views.watch, name="watch"),
]

from django.apps import AppConfig


class FlowExplorerConfig(AppConfig):
    name = "flow_explorer"
    verbose_name = "Flow Explorer"
    default_auto_field = "django.db.models.AutoField"

    def ready(self):
        from django.db.backends.signals import connection_created

        from . import checks, conf, serializers, signals, sql  # noqa: F401 (checks registers itself)

        serializers.register()
        signals.connect()
        # Permanent (no-op unless recording) SQL capture on every connection, in
        # every thread: request threads, ASGI worker threads and Celery workers.
        connection_created.connect(sql.on_connection_created,
                                   dispatch_uid="flow_explorer_sql")
        try:
            import celery  # noqa: F401
        except ImportError:
            return
        from flowtrack.integrations import celery as flow_celery

        flow_celery.install(config=conf.trace_config, db=lambda: conf.get()["STORAGE_PATH"],
                            enabled=conf.tasks_enabled)

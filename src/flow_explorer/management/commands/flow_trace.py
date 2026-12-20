"""Record any management command as an execution:

    python manage.py flow_trace <command> [args...]
"""

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from flowtrace.tracer import Tracer

from ... import conf
from ...sql import ensure_wrappers


class Command(BaseCommand):
    help = "Run another management command while recording its execution in Flow Explorer."

    def add_arguments(self, parser):
        parser.add_argument("command_name")
        parser.add_argument("args", nargs="*")

    def handle(self, command_name, *args, **options):
        if not conf.enabled():
            raise CommandError("Flow Explorer is disabled (it needs DEBUG = True unless "
                               "FLOW_EXPLORER['REQUIRE_DEBUG'] is False).")
        tracer = Tracer(conf.trace_config(), label=f"manage.py {command_name} {' '.join(args)}".strip(),
                        kind="command")
        tracer.meta["command"] = {"name": command_name, "args": list(args)}
        ensure_wrappers()
        tracer.start()
        try:
            call_command(command_name, *args)
        except BaseException as exc:
            tracer.stop()
            tracer.record_exception(exc)
            raise
        else:
            tracer.stop()
        finally:
            conf.store().save(tracer.to_dict())
            self.stderr.write(f"flow_explorer: recorded {len(tracer.calls) - 1} calls, "
                              f"{len(tracer.queries)} queries (id {tracer.id})")

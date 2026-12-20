"""Model operation events (save/delete), linked to the function and the SQL
query that performed them."""

from __future__ import annotations

from django.db.models.signals import post_delete, post_save

from flowtrack.tracer import current


def _event(kind, sender, instance, **extra):
    tracer = current()
    if tracer is None:
        return
    from . import conf

    if not conf.get()["CAPTURE_MODEL_EVENTS"]:
        return
    tracer.add_event(kind, {
        "model": sender._meta.label,
        "pk": tracer.serializer.dump(instance.pk),
        "instance": tracer.serializer.dump(instance),
        "query": tracer.queries[-1]["idx"] if tracer.queries else None,
        **extra,
    })


def _saved(sender, instance, created, raw=False, update_fields=None, **kw):
    _event("model.create" if created else "model.update", sender, instance,
           update_fields=sorted(update_fields) if update_fields else None)


def _deleted(sender, instance, **kw):
    _event("model.delete", sender, instance)


def connect():
    post_save.connect(_saved, dispatch_uid="flow_explorer_post_save")
    post_delete.connect(_deleted, dispatch_uid="flow_explorer_post_delete")

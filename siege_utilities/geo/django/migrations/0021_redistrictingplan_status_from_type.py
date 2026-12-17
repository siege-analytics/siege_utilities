"""Correct the 0009 plan_status backfill for plans that were never adopted (#1599).

0009 added ``plan_status`` with ``default="enacted"``, so every existing row,
including ``plan_type="proposed"`` and ``"alternative"`` plans, became
"enacted" and therefore active for ``for_date()`` and ``active()``. This data
migration sets ``plan_status="proposed"`` on exactly those rows: status still
"enacted" and type "proposed" or "alternative". It changes no schema, no row
of an adopted type (enacted, court-ordered, commission), and no status other
than "enacted", so a status set deliberately after 0009 (challenged,
invalidated, superseded, rejected) is kept.

The reverse is a no-op: after this migration a corrected row cannot be told
apart from one that was set to "proposed" on purpose.
"""

from django.db import migrations

NOT_ADOPTED_PLAN_TYPES = ("proposed", "alternative")


def status_from_type(apps, schema_editor):
    alias = schema_editor.connection.alias
    plan = apps.get_model("siege_geo", "RedistrictingPlan")
    plan.objects.using(alias).filter(
        plan_status="enacted",
        plan_type__in=NOT_ADOPTED_PLAN_TYPES,
    ).update(plan_status="proposed")


class Migration(migrations.Migration):

    dependencies = [
        ("siege_geo", "0020_seat_uniqueness"),
    ]

    operations = [
        migrations.RunPython(status_from_type, migrations.RunPython.noop),
    ]

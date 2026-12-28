"""Tie seat ``senate_class`` to U.S. Senate seats (#1910, follow-up to #1623).

0020 split seat identity into ``seat_identity_with_senate_class``
(``senate_class IS NOT NULL``) and ``seat_identity_without_senate_class``
(``senate_class IS NULL``), but nothing tied the class to the office. That
left two gaps (#1910 item (a)):

- a ``US_SENATE`` row with ``senate_class`` NULL could coexist with classed
  ``US_SENATE`` rows for the same ``(office, state, district_label)``; and
- a non-Senate office could carry a spurious ``senate_class``.

This migration adds ``seat_senate_class_matches_office``, a CheckConstraint
enforcing the rule that every ``US_SENATE`` seat carries a class in 1..3 and
no other office carries a class at all. That additionally bounds the class to
1..3 at the database level (previously only the field ``choices`` list and the
``PositiveSmallIntegerField`` ``>= 0`` check applied). The SQL schema enforces
the same rule in ``V0006__seat_senate_class_matches_office.sql``.

Adding the constraint rejects rows that were valid under 0023, so a read-only
precheck (the 0020 pattern) counts the violating rows first and, if any exist,
fails with the total, a bounded list of their primary keys and the constraint
name. It never deletes, merges or reassigns rows. The data owner reconciles
them and reruns the migration. A row inserted concurrently between the
precheck and ``AddConstraint`` is still rejected by the constraint.
"""

from django.db import migrations, models

CONSTRAINT = "seat_senate_class_matches_office"
VIOLATION_SAMPLE_LIMIT = 20


def reject_senate_class_office_mismatch(apps, schema_editor):
    """Raise RuntimeError if existing rows would violate the office/class rule.

    Read-only: it uses the historical Seat model on the migrating connection's
    alias, and it only counts and lists primary keys.
    """
    alias = schema_editor.connection.alias
    seat = apps.get_model("siege_geo", "Seat")
    violating = seat.objects.using(alias).filter(
        (models.Q(office="US_SENATE") & ~models.Q(senate_class__in=[1, 2, 3]))
        | (~models.Q(office="US_SENATE") & models.Q(senate_class__isnull=False))
    )
    total = violating.count()
    if total == 0:
        return
    sample = list(
        violating.order_by("pk").values_list("pk", flat=True)[:VIOLATION_SAMPLE_LIMIT]
    )
    shown = ", ".join(str(pk) for pk in sample)
    raise RuntimeError(
        f"Cannot apply siege_geo 0024_seat_senate_class_matches_office: constraint "
        f"{CONSTRAINT} requires every US_SENATE seat to carry a class in 1..3 and "
        f"every other office to carry none, but {total} row(s) violate it "
        f"(database alias {alias!r}). "
        f"Lowest primary keys, {len(sample)} of {total}: {shown}. "
        "This migration changed no rows or constraints. "
        "The application/data owner must reconcile these seats "
        "(set a 1..3 class on US_SENATE seats, clear senate_class on all "
        "other offices) under their own authority, then rerun the migration."
    )


class Migration(migrations.Migration):

    dependencies = [
        ("siege_geo", "0023_urbanarea_population"),
    ]

    operations = [
        # Record the help_text change on senate_class. This alters no database
        # schema (help_text is Django-side state only); it keeps the model and
        # migration graph in agreement.
        migrations.AlterField(
            model_name="seat",
            name="senate_class",
            field=models.PositiveSmallIntegerField(
                blank=True,
                choices=[(1, "Class I"), (2, "Class II"), (3, "Class III")],
                help_text=(
                    "Senate class — required for US_SENATE (1, 2, or 3), "
                    "must be NULL for every other office "
                    "(enforced by seat_senate_class_matches_office)"
                ),
                null=True,
            ),
        ),
        # Read-only precheck: runs before the constraint change, reverses as a
        # no-op. The model_name hint lets database routers treat it like the
        # Seat operation below, so a router cannot skip the check but run it.
        migrations.RunPython(
            reject_senate_class_office_mismatch,
            migrations.RunPython.noop,
            hints={"model_name": "seat"},
        ),
        migrations.AddConstraint(
            model_name="seat",
            constraint=models.CheckConstraint(
                # senate_class__isnull=False guards the IN test: without it,
                # `senate_class IN (1,2,3)` is NULL for a classless US_SENATE
                # row, and a CHECK passes on NULL — the row would slip through.
                condition=(
                    models.Q(
                        office="US_SENATE",
                        senate_class__isnull=False,
                        senate_class__in=[1, 2, 3],
                    )
                    | (
                        ~models.Q(office="US_SENATE")
                        & models.Q(senate_class__isnull=True)
                    )
                ),
                name=CONSTRAINT,
            ),
        ),
    ]

"""The weight log becomes body measurements (weight, waist or both), and every exercise gets a
log of the weights used for it."""
import re

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

# How sessions generated before 0003 listed an exercise in their details.
OLD_LINE = re.compile(
    r'^(?P<name>[^:\n]{1,80}): (?P<sets>[1-3]) \u00d7 (?P<reps>\d{1,2}(?: to \d{1,2})?(?: each side| seconds)?)$'
)


def exercises_out_of_details(apps, schema_editor):
    """Give strength sessions from before 0003 a real list of exercises, so that weights can be
    logged for them. Only lines in exactly the generated form are moved."""
    ActivityEntry = apps.get_model('wellness', 'ActivityEntry')
    for entry in ActivityEntry.objects.filter(
        activity__in=('strength_training', 'bodyweight_exercises'), exercises=[],
    ):
        exercises, rest = [], []
        for line in entry.details.splitlines():
            match = OLD_LINE.match(line)
            if match:
                reps = match['reps'].replace(' each side', '/side').replace(' to ', '\u2013').replace(' seconds', ' s')
                exercises.append({'name': match['name'], 'sets': int(match['sets']), 'reps': reps})
            else:
                rest.append(line)
        if exercises:
            entry.exercises, entry.details = exercises, '\n'.join(rest)
            entry.save(update_fields=['exercises', 'details'])


def drop_entries_without_a_weight(apps, schema_editor):
    """Only when going back: the weight log cannot hold a day with just a waist."""
    apps.get_model('wellness', 'BodyMeasurement').objects.filter(weight_kg=None).delete()


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('wellness', '0003_plans_numbers_and_weight'),
    ]

    operations = [
        migrations.RenameModel(old_name='WeightEntry', new_name='BodyMeasurement'),
        migrations.AlterModelOptions(name='bodymeasurement', options={'ordering': ['-date']}),
        migrations.RemoveConstraint(model_name='bodymeasurement', name='wellness_weightentry_one_a_day'),
        migrations.RemoveConstraint(model_name='bodymeasurement', name='wellness_weightentry_is_a_plausible_weight'),
        migrations.AlterField(
            model_name='bodymeasurement', name='weight_kg',
            field=models.DecimalField(blank=True, decimal_places=1, max_digits=4, null=True),
        ),
        migrations.RunPython(migrations.RunPython.noop, drop_entries_without_a_weight),
        migrations.AddField(
            model_name='bodymeasurement', name='waist_cm',
            field=models.DecimalField(blank=True, decimal_places=1, max_digits=4, null=True),
        ),
        migrations.AddConstraint(
            model_name='bodymeasurement',
            constraint=models.UniqueConstraint(fields=('user', 'date'), name='wellness_bodymeasurement_one_a_day'),
        ),
        migrations.AddConstraint(
            model_name='bodymeasurement',
            constraint=models.CheckConstraint(
                condition=models.Q(('weight_kg__isnull', False), ('waist_cm__isnull', False), _connector='OR'),
                name='wellness_bodymeasurement_has_a_measurement',
            ),
        ),
        migrations.AddConstraint(
            model_name='bodymeasurement',
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ('weight_kg__isnull', True), models.Q(('weight_kg__gte', 25), ('weight_kg__lte', 400)),
                    _connector='OR',
                ),
                name='wellness_bodymeasurement_plausible_weight',
            ),
        ),
        migrations.AddConstraint(
            model_name='bodymeasurement',
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ('waist_cm__isnull', True), models.Q(('waist_cm__gte', 40), ('waist_cm__lte', 250)),
                    _connector='OR',
                ),
                name='wellness_bodymeasurement_plausible_waist',
            ),
        ),
        migrations.CreateModel(
            name='LiftEntry',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('date', models.DateField()),
                ('exercise', models.CharField(max_length=80)),
                ('key', models.CharField(max_length=80)),
                ('weight_kg', models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True)),
                ('load', models.CharField(choices=[
                    ('each', 'each dumbbell or kettlebell'), ('plates', 'plates, both sides together'),
                    ('total', 'bar and plates together'), ('machine', 'machine or cable'),
                    ('band', 'resistance of the band'), ('added', 'added to body weight'),
                ], max_length=10)),
                ('reps', models.PositiveSmallIntegerField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('user', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, related_name='+', to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={
                'verbose_name_plural': 'lift entries',
                'ordering': ['-date', 'id'],
                'constraints': [
                    models.UniqueConstraint(fields=('user', 'key', 'date'), name='wellness_liftentry_one_a_day'),
                    models.CheckConstraint(
                        condition=models.Q(('weight_kg__isnull', False), ('reps__isnull', False), _connector='OR'),
                        name='wellness_liftentry_has_weight_or_reps',
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ('weight_kg__isnull', True), models.Q(('weight_kg__gte', 0), ('weight_kg__lte', 1000)),
                            _connector='OR',
                        ),
                        name='wellness_liftentry_plausible_weight',
                    ),
                    models.CheckConstraint(
                        condition=models.Q(
                            ('reps__isnull', True), models.Q(('reps__gte', 1), ('reps__lte', 200)), _connector='OR',
                        ),
                        name='wellness_liftentry_plausible_reps',
                    ),
                ],
            },
        ),
        migrations.RunPython(exercises_out_of_details, migrations.RunPython.noop),
    ]

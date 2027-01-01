from django.conf import settings
from django.db import models
from django.db.models import Q


class WellnessRecord(models.Model):
    class RecordType(models.TextChoices):
        WORKOUT = 'workout', 'Workout'
        MEASUREMENT = 'measurement', 'Measurement'
        NUTRITION = 'nutrition', 'Nutrition'
        SLEEP = 'sleep', 'Sleep'

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name='wellness_records'
    )
    goal = models.ForeignKey(
        'goals.Goal', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='wellness_records'
    )
    record_type = models.CharField(max_length=15, choices=RecordType.choices)
    data = models.JSONField()
    recorded_date = models.DateField()
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-recorded_date', '-created_at']
        indexes = [
            models.Index(fields=['user', 'record_type', 'recorded_date']),
        ]

    def __str__(self):
        return f'{self.record_type} — {self.recorded_date}'


class Day(models.IntegerChoices):
    """Numbered like ``date.weekday()``."""

    MONDAY = 0, 'Monday'
    TUESDAY = 1, 'Tuesday'
    WEDNESDAY = 2, 'Wednesday'
    THURSDAY = 3, 'Thursday'
    FRIDAY = 4, 'Friday'
    SATURDAY = 5, 'Saturday'
    SUNDAY = 6, 'Sunday'


class WeekEntry(models.Model):
    """One line of a person's normal week (Monday to Sunday).

    A week repeats until it is changed: it says what someone usually does or plans to do,
    not what happened on a date (that is ``WellnessRecord``).

    ``source`` decides what generating may replace. A suggestion is replaced the next time a
    week is generated; anything the person added, or changed, is theirs and is left alone.
    """

    class Source(models.TextChoices):
        ADDED = 'added', 'Added by you'
        SUGGESTED = 'suggested', 'Suggested'

    MAX_TITLE = 120
    MAX_DETAILS = 1500
    MAX_MINUTES = 720

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    day = models.PositiveSmallIntegerField(choices=Day.choices)
    title = models.CharField(max_length=MAX_TITLE)
    details = models.TextField(blank=True, default='')
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.ADDED)
    # The library items the wording came from, so that it can be checked again when the
    # profile changes (a new allergy, a new injury). Empty for the person's own words.
    built_from = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ['day', 'id']
        constraints = [
            models.CheckConstraint(
                condition=Q(day__lte=6), name='%(app_label)s_%(class)s_day_is_in_the_week',
            ),
        ]

    def __str__(self):
        # No title: it is the person's own text, and str() ends up in admin pages and logs.
        return f'{self._meta.verbose_name} {self.pk} ({self.get_day_display()})'

    @property
    def is_suggested(self) -> bool:
        return self.source == self.Source.SUGGESTED


class ActivityEntry(WeekEntry):
    class Activity(models.TextChoices):
        """The questionnaire's activities, plus a catch-all for anything else."""

        WALKING = 'walking', 'Walking'
        RUNNING = 'running', 'Running'
        STRENGTH = 'strength_training', 'Strength training'
        BODYWEIGHT = 'bodyweight_exercises', 'Bodyweight exercises'
        CYCLING = 'cycling', 'Cycling'
        SWIMMING = 'swimming', 'Swimming'
        YOGA = 'yoga', 'Yoga'
        PILATES = 'pilates', 'Pilates'
        STRETCHING = 'stretching_mobility', 'Stretching and mobility'
        HIIT = 'hiit', 'High-intensity intervals'
        DANCE = 'dance', 'Dance'
        HIKING = 'hiking', 'Hiking'
        TEAM_SPORTS = 'team_sports', 'Team sports'
        RACKET_SPORTS = 'racket_sports', 'Racket sports'
        MARTIAL_ARTS = 'martial_arts', 'Martial arts'
        OTHER = 'other', 'Other exercise'

    class Effort(models.IntegerChoices):
        GENTLE = 1, 'Gentle'
        MODERATE = 2, 'Moderate'
        HARD = 3, 'Hard'

    class Time(models.TextChoices):
        """In the order of the day."""

        EARLY_MORNING = 'early_morning', 'Early morning'
        MORNING = 'morning', 'Morning'
        MIDDAY = 'midday', 'Midday'
        AFTERNOON = 'afternoon', 'Afternoon'
        EVENING = 'evening', 'Evening'
        LATE_EVENING = 'late_evening', 'Late evening'

    activity = models.CharField(max_length=30, choices=Activity.choices)
    minutes = models.PositiveSmallIntegerField()
    effort = models.PositiveSmallIntegerField(choices=Effort.choices, null=True, blank=True)
    time_of_day = models.CharField(max_length=15, choices=Time.choices, blank=True, default='')
    # A strength session's exercises in order, each {"name", "sets", "reps"} (wellness/exercises.py).
    exercises = models.JSONField(default=list, blank=True)

    class Meta(WeekEntry.Meta):
        verbose_name = 'activity entry'
        verbose_name_plural = 'activity entries'
        constraints = [
            *WeekEntry.Meta.constraints,
            models.CheckConstraint(
                condition=Q(minutes__gte=1, minutes__lte=WeekEntry.MAX_MINUTES),
                name='wellness_activityentry_minutes_fit_in_a_day',
            ),
        ]


class MealEntry(WeekEntry):
    class Slot(models.TextChoices):
        """The questionnaire's meals and snacks, in the order of the day."""

        BREAKFAST = 'breakfast', 'Breakfast'
        MID_MORNING_SNACK = 'mid_morning_snack', 'Mid-morning snack'
        LUNCH = 'lunch', 'Lunch'
        AFTERNOON_SNACK = 'afternoon_snack', 'Afternoon snack'
        DINNER = 'dinner', 'Dinner'
        EVENING_SNACK = 'evening_snack', 'Evening snack'

    slot = models.CharField(max_length=20, choices=Slot.choices)
    # Minutes to prepare it.
    minutes = models.PositiveSmallIntegerField(null=True, blank=True)
    # For one serving. Estimated for suggestions; optional for what someone adds themselves.
    calories = models.PositiveSmallIntegerField(null=True, blank=True)
    protein_g = models.PositiveSmallIntegerField(null=True, blank=True)
    carbs_g = models.PositiveSmallIntegerField(null=True, blank=True)
    fat_g = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta(WeekEntry.Meta):
        verbose_name = 'meal entry'
        verbose_name_plural = 'meal entries'
        constraints = [
            *WeekEntry.Meta.constraints,
            models.CheckConstraint(
                condition=Q(minutes__isnull=True) | Q(minutes__lte=WeekEntry.MAX_MINUTES),
                name='wellness_mealentry_minutes_fit_in_a_day',
            ),
        ]


class PlannerRun(models.Model):
    """One time the heavy model was asked for a week of activity or meals.

    Asking is slow and paid for, so a person has at most one request in flight for each part of
    their week, and only so many in a day (``wellness/runs.py``). This says that it happened and
    how it went, never what was asked or answered.
    """

    class Part(models.TextChoices):
        ACTIVITY = 'activity', 'Activity'
        NUTRITION = 'nutrition', 'Nutrition'

    class Status(models.TextChoices):
        RUNNING = 'running', 'Running'
        DONE = 'done', 'Done'
        FAILED = 'failed', 'Failed'

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    part = models.CharField(max_length=10, choices=Part.choices)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.RUNNING)
    error_code = models.CharField(max_length=40, blank=True, default='')
    tokens = models.PositiveIntegerField(null=True, blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-started_at', '-id']
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'part'], condition=Q(status='running'),
                name='wellness_plannerrun_one_in_flight',
            ),
        ]
        indexes = [models.Index(fields=['user', 'started_at'], name='wellness_plannerrun_recent')]

    def __str__(self):
        return f'planner run {self.pk} ({self.part}, {self.status})'


class BodyMeasurement(models.Model):
    """What someone measured on a date: their body weight, their waist, or both.

    The newest weight is also kept as the profile's weight answer, so there is one current
    value (``wellness/progress.py``). It is body data: erased with an under-18 answer, hidden
    in the admin, and never put in ``str()``.
    """

    MIN_KG, MAX_KG = 25, 400
    MIN_CM, MAX_CM = 40, 250
    MAX_NOTE = 200

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    date = models.DateField()
    weight_kg = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    waist_cm = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    note = models.CharField(max_length=MAX_NOTE, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date']
        constraints = [
            models.UniqueConstraint(fields=['user', 'date'], name='wellness_bodymeasurement_one_a_day'),
            models.CheckConstraint(
                condition=Q(weight_kg__isnull=False) | Q(waist_cm__isnull=False),
                name='wellness_bodymeasurement_has_a_measurement',
            ),
            models.CheckConstraint(
                condition=Q(weight_kg__isnull=True) | Q(weight_kg__gte=25, weight_kg__lte=400),
                name='wellness_bodymeasurement_plausible_weight',
            ),
            models.CheckConstraint(
                condition=Q(waist_cm__isnull=True) | Q(waist_cm__gte=40, waist_cm__lte=250),
                name='wellness_bodymeasurement_plausible_waist',
            ),
        ]

    def __str__(self):
        return f'body measurement {self.pk} ({self.date})'


class LiftEntry(models.Model):
    """The weight someone used for one exercise on a date, in their heaviest set.

    It is kept under the exercise's name and not tied to a session of the week: generating a
    week replaces its sessions, and the history has to outlive them. ``key`` is the name as
    ``exercises.key_of`` reads it, so "Lat Pulldown" and "lat pull-downs" share one history.
    """

    class Load(models.TextChoices):
        """What the number counts. Only weights counted the same way are ever compared."""

        EACH = 'each', 'each dumbbell or kettlebell'
        PLATES = 'plates', 'plates, both sides together'
        TOTAL = 'total', 'bar and plates together'
        MACHINE = 'machine', 'machine or cable'
        BAND = 'band', 'resistance of the band'
        ADDED = 'added', 'added to body weight'

    MAX_NAME = 80
    MAX_KG, MAX_REPS = 1000, 200

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    date = models.DateField()
    exercise = models.CharField(max_length=MAX_NAME)
    key = models.CharField(max_length=MAX_NAME)
    # Nothing for an exercise done with body weight alone; then the repetitions are the progress.
    weight_kg = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    load = models.CharField(max_length=10, choices=Load.choices)
    reps = models.PositiveSmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date', 'id']  # within a day, in the order of the session
        verbose_name_plural = 'lift entries'
        constraints = [
            models.UniqueConstraint(fields=['user', 'key', 'date'], name='wellness_liftentry_one_a_day'),
            models.CheckConstraint(
                condition=Q(weight_kg__isnull=False) | Q(reps__isnull=False),
                name='wellness_liftentry_has_weight_or_reps',
            ),
            models.CheckConstraint(
                condition=Q(weight_kg__isnull=True) | Q(weight_kg__gte=0, weight_kg__lte=1000),
                name='wellness_liftentry_plausible_weight',
            ),
            models.CheckConstraint(
                condition=Q(reps__isnull=True) | Q(reps__gte=1, reps__lte=200),
                name='wellness_liftentry_plausible_reps',
            ),
        ]

    def __str__(self):
        return f'lift entry {self.pk} ({self.date})'

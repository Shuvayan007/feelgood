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

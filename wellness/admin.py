from django.contrib import admin

from .models import ActivityEntry, MealEntry, WellnessRecord


@admin.register(WellnessRecord)
class WellnessRecordAdmin(admin.ModelAdmin):
    list_display = ['record_type', 'user', 'recorded_date', 'goal', 'created_at']
    list_filter = ['record_type', 'recorded_date']


class WeekEntryAdmin(admin.ModelAdmin):
    """Lists say whose and when, not what: titles and notes are the person's own words."""

    list_filter = ['source', 'day']
    list_select_related = ['user']
    search_fields = ['user__email']
    readonly_fields = ['built_from']


@admin.register(ActivityEntry)
class ActivityEntryAdmin(WeekEntryAdmin):
    list_display = ['id', 'user', 'day', 'activity', 'minutes', 'source', 'updated_at']


@admin.register(MealEntry)
class MealEntryAdmin(WeekEntryAdmin):
    list_display = ['id', 'user', 'day', 'slot', 'source', 'updated_at']

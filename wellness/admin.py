from django.contrib import admin

from .models import ActivityEntry, BodyMeasurement, LiftEntry, MealEntry, PlannerRun, WellnessRecord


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


@admin.register(PlannerRun)
class PlannerRunAdmin(admin.ModelAdmin):
    """What the heavy model was asked for and what it took. A record, so read only."""

    list_display = ['started_at', 'user', 'part', 'status', 'error_code', 'tokens', 'finished_at']
    list_filter = ['status', 'part']
    list_select_related = ['user']
    search_fields = ['user__email']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(BodyMeasurement, LiftEntry)
class LogAdmin(admin.ModelAdmin):
    """What people measure and lift is body data: who logged and when, never the numbers or
    the words. Read only, so that the profile cannot fall out of step with the log."""

    list_display = ['id', 'user', 'date', 'updated_at']
    list_select_related = ['user']
    search_fields = ['user__email']
    fields = ['user', 'date', 'created_at', 'updated_at']
    readonly_fields = fields

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

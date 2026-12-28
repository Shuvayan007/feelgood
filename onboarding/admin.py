import json

from django.contrib import admin

from . import catalog as catalog_registry
from .models import OnboardingSession, ProfileAnswer, ProfileAnswerDraft


def _hide_value(field_id: str, version: int) -> bool:
    """Sensitive (or unrecognised) answers are never shown in the admin."""
    try:
        field = catalog_registry.get_catalog(version).get(field_id)
    except KeyError:
        return True
    return field is None or field.is_sensitive


class ReadOnlyAdmin(admin.ModelAdmin):
    """Answers change only through ProfileService; staff can view and delete (erasure requests)."""

    list_select_related = ['user']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(OnboardingSession)
class OnboardingSessionAdmin(ReadOnlyAdmin):
    list_display = [
        'user', 'questionnaire_version', 'status', 'current_section', 'started_at', 'updated_at',
        'completed_at',
    ]
    list_filter = ['status', 'questionnaire_version']
    search_fields = ['user__email']


@admin.register(ProfileAnswer)
class ProfileAnswerAdmin(ReadOnlyAdmin):
    list_display = ['user', 'field_id', 'status', 'source', 'question_version', 'updated_at']
    list_filter = ['status', 'source', 'question_version']
    search_fields = ['user__email', 'field_id']
    exclude = ['value']
    readonly_fields = ['shown_value']

    @admin.display(description='Value')
    def shown_value(self, obj):
        if obj.value is None:
            return '-'
        if _hide_value(obj.field_id, obj.question_version):
            return '[hidden: sensitive]'
        return json.dumps(obj.value)


@admin.register(ProfileAnswerDraft)
class ProfileAnswerDraftAdmin(ReadOnlyAdmin):
    list_display = ['user', 'field_id', 'source', 'question_version', 'updated_at']
    list_filter = ['source', 'question_version']
    search_fields = ['user__email', 'field_id']
    exclude = ['value']
    readonly_fields = ['shown_value']

    @admin.display(description='Value')
    def shown_value(self, obj):
        if _hide_value(obj.field_id, obj.question_version):
            return '[hidden: sensitive]'
        return json.dumps(obj.value)

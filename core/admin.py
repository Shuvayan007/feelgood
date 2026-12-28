from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import User, UserProfile


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ['email', 'is_active', 'is_staff', 'date_joined']
    list_filter = ['is_active', 'is_staff']
    search_fields = ['email']
    ordering = ['-date_joined']
    fieldsets = (
        (None, {'fields': ('email', 'password')}),
        ('Permissions', {'fields': ('is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions')}),
    )
    add_fieldsets = (
        (None, {
            'classes': ('wide',),
            'fields': ('email', 'password1', 'password2'),
        }),
    )


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ['user', 'display_name', 'timezone', 'onboarding_state']
    search_fields = ['user__email', 'display_name']
    # These mirror questionnaire answers and are maintained by ProfileService; editing
    # them here would put them out of step with the canonical answers.
    readonly_fields = [
        'display_name', 'age_range', 'timezone', 'schedule_type', 'available_hours_per_week',
        'legacy_onboarding_completed', 'profile_data', 'privacy_settings', 'created_at', 'updated_at',
    ]

    @admin.display(description='Onboarding')
    def onboarding_state(self, obj):
        from onboarding.services import onboarding_status

        return onboarding_status(obj.user).replace('_', ' ')

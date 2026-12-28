from decimal import Decimal

from django.db import migrations

# Legacy UserProfile column -> questionnaire v1 question. Only values the user supplied
# AND that are valid for the question are carried over, and only as *drafts*: the user
# still has to review and confirm them. Nothing is invented and eligibility is never
# inferred (an age range is not an explicit "I am 18 or older").
LEGACY_FIELDS = (
    ('display_name', 'communication.preferred_name'),
    ('age_range', 'body.age_range'),
    ('timezone', 'communication.timezone'),
    ('schedule_type', 'schedule.work_pattern'),
    ('available_hours_per_week', 'schedule.weekly_hours_budget'),
)
# The column default is indistinguishable from "never set", so it is not user data.
UNSET_VALUES = {'timezone': 'UTC'}


def backfill_legacy_drafts(apps, schema_editor):
    # Released catalog versions are immutable, so reading v1 here is stable.
    from onboarding.catalog import get_catalog
    from onboarding.catalog.types import ValueInvalid

    catalog = get_catalog(1)
    UserProfile = apps.get_model('core', 'UserProfile')
    Answer = apps.get_model('onboarding', 'ProfileAnswer')
    Draft = apps.get_model('onboarding', 'ProfileAnswerDraft')

    for profile in UserProfile.objects.all().iterator():
        taken = set(Answer.objects.filter(user_id=profile.user_id).values_list('field_id', flat=True))
        taken |= set(Draft.objects.filter(user_id=profile.user_id).values_list('field_id', flat=True))
        for attr, field_id in LEGACY_FIELDS:
            raw = getattr(profile, attr)
            if raw is None or raw == '' or UNSET_VALUES.get(attr) == raw or field_id in taken:
                continue
            if isinstance(raw, Decimal):
                raw = float(raw)
            field = catalog.field(field_id)
            try:
                value = field.type.clean(raw)
            except ValueInvalid:
                continue  # not compatible with the question; it stays in the legacy column
            Draft.objects.create(
                user_id=profile.user_id, field_id=field_id, value=value,
                unit=field.unit or '', question_version=1, source='legacy_profile',
            )


def remove_legacy_drafts(apps, schema_editor):
    # Safe to reverse: every draft here was derived from legacy columns that are untouched.
    apps.get_model('onboarding', 'ProfileAnswerDraft').objects.filter(source='legacy_profile').delete()


class Migration(migrations.Migration):

    dependencies = [
        ('onboarding', '0001_initial'),
        ('core', '0002_userprofile_legacy_onboarding_completed'),
    ]

    operations = [
        migrations.RunPython(backfill_legacy_drafts, remove_legacy_drafts),
    ]

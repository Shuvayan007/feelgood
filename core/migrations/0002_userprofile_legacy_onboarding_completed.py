from django.db import migrations, models


class Migration(migrations.Migration):
    """Retain the old completion flag as legacy data instead of dropping it.

    A rename (not remove + add) keeps every existing value. Access is no longer derived
    from it: all accounts must complete the current questionnaire.
    """

    dependencies = [
        ('core', '0001_initial'),
    ]

    operations = [
        migrations.RenameField(
            model_name='userprofile',
            old_name='onboarding_completed',
            new_name='legacy_onboarding_completed',
        ),
        migrations.AlterField(
            model_name='userprofile',
            name='legacy_onboarding_completed',
            field=models.BooleanField(
                default=False,
                editable=False,
                help_text='Completion flag from before the questionnaire existed. '
                          'Kept for review only; it is never used to grant access.',
            ),
        ),
    ]

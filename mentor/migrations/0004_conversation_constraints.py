from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('mentor', '0003_close_duplicate_onboarding_conversations'),
    ]

    operations = [
        # At most one live onboarding conversation per user, so concurrent "start
        # onboarding" requests cannot create parallel chats.
        migrations.AddConstraint(
            model_name='conversation',
            constraint=models.UniqueConstraint(
                condition=models.Q(('is_active', True), ('purpose', 'onboarding')),
                fields=('user',),
                name='one_active_onboarding_conversation_per_user',
            ),
        ),
        # Repeating a create request with the same key returns the same conversation.
        migrations.AddConstraint(
            model_name='conversation',
            constraint=models.UniqueConstraint(
                condition=models.Q(('creation_key__isnull', False)),
                fields=('user', 'creation_key'),
                name='unique_conversation_creation_key_per_user',
            ),
        ),
    ]

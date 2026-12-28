from django.db import migrations

CHUNK = 500


def close_duplicate_onboarding_conversations(apps, schema_editor):
    """Keep at most one live onboarding conversation per user, so the constraint added next
    can be created on a database that already holds several.

    The most recently active one stays live. The others are only marked inactive: nothing
    is deleted, no message changes, and ``update()`` leaves ``last_message_at`` alone, so
    the conversation history keeps its order.
    """
    Conversation = apps.get_model('mentor', 'Conversation')
    live = (
        Conversation.objects.filter(purpose='onboarding', is_active=True)
        .order_by('user_id', '-last_message_at', '-id')
        .values_list('pk', 'user_id')
    )
    kept_for, surplus = set(), []
    for pk, user_id in live.iterator():
        if user_id in kept_for:
            surplus.append(pk)
        else:
            kept_for.add(user_id)
    for start in range(0, len(surplus), CHUNK):
        Conversation.objects.filter(pk__in=surplus[start:start + CHUNK]).update(is_active=False)


class Migration(migrations.Migration):

    dependencies = [
        ('mentor', '0002_conversation_creation_key'),
    ]

    operations = [
        # Nothing to undo: the closed conversations simply stay closed.
        migrations.RunPython(close_duplicate_onboarding_conversations, migrations.RunPython.noop),
    ]

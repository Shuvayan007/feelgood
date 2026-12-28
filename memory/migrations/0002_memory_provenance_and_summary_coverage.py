import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models
from django.db.models import F, Q


def backfill_last_observed(apps, schema_editor):
    """Existing entries were "observed" when they were created."""
    MemoryEntry = apps.get_model('memory', 'MemoryEntry')
    MemoryEntry.objects.update(last_observed_at=F('created_at'))


def keep_the_newest_summary_per_conversation(apps, schema_editor):
    """The model now allows one summary per conversation. Older rows are superseded derived
    data (no code ever wrote more than one), so only the newest is kept."""
    ConversationSummary = apps.get_model('memory', 'ConversationSummary')
    seen = set()
    for pk, conversation_id in ConversationSummary.objects.order_by(
        '-created_at', '-id'
    ).values_list('pk', 'conversation_id'):
        if conversation_id in seen:
            ConversationSummary.objects.filter(pk=pk).delete()
        seen.add(conversation_id)


class Migration(migrations.Migration):

    dependencies = [
        ('memory', '0001_initial'),
        ('mentor', '0004_conversation_constraints'),
    ]

    operations = [
        # ── memory entries: provenance, verification, supersession ──
        migrations.AddField(
            model_name='memoryentry',
            name='source_message',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.CASCADE,
                related_name='derived_memories', to='mentor.message',
            ),
        ),
        migrations.AddField(
            model_name='memoryentry',
            name='evidence_checked_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='memoryentry',
            name='content_key',
            field=models.CharField(blank=True, default='', max_length=64),
        ),
        migrations.AddField(
            model_name='memoryentry',
            name='last_observed_at',
            field=models.DateTimeField(default=django.utils.timezone.now),
        ),
        migrations.AddField(
            model_name='memoryentry',
            name='superseded_by',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='replaces', to='memory.memoryentry',
            ),
        ),
        migrations.RunPython(backfill_last_observed, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='memoryentry',
            constraint=models.UniqueConstraint(
                condition=Q(('evidence_checked_at__isnull', False), ('source_conversation__isnull', False)),
                fields=('user', 'source_conversation', 'content_key'),
                name='memory_one_checked_entry_per_source_and_content',
            ),
        ),
        migrations.AddConstraint(
            model_name='memoryentry',
            constraint=models.CheckConstraint(
                condition=Q(('evidence_checked_at__isnull', True), models.Q(('content_key', ''), _negated=True), _connector='OR'),
                name='memory_checked_entries_have_a_content_key',
            ),
        ),
        # ── conversation summaries: coverage by message id, one per conversation ──
        migrations.AddField(
            model_name='conversationsummary',
            name='message_count',
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='conversationsummary',
            name='updated_at',
            field=models.DateTimeField(auto_now=True, default=django.utils.timezone.now),
            preserve_default=False,
        ),
        migrations.RunPython(keep_the_newest_summary_per_conversation, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='conversationsummary',
            constraint=models.UniqueConstraint(
                fields=('conversation',), name='memory_one_summary_per_conversation',
            ),
        ),
    ]

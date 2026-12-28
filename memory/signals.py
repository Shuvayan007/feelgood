"""Keep derived data consistent with the conversation it came from.

``ProfileService`` is the only writer of the canonical profile, and nothing here touches it:
deleting a conversation removes what was *derived* from it (messages, its summary, what the
mentor remembered from it) and leaves the confirmed profile alone.
"""
from django.db.models.signals import post_save, pre_delete
from django.dispatch import receiver

from mentor.models import Conversation, Message

from . import services
from .models import ConversationSummary


@receiver(pre_delete, sender=Conversation, dispatch_uid='memory_purge_conversation_memories')
def purge_memories_derived_from_conversation(sender, instance, **kwargs):
    """Remove what the mentor remembered from a conversation as part of deleting it.

    ``MemoryEntry.source_conversation`` is ``SET_NULL``, so without this every entry would be
    left behind as an orphan that no longer says where it came from, and could never again be
    removed with its conversation. Django sends ``pre_delete`` before it applies the
    ``SET_NULL`` updates and inside the delete's own transaction, for every way a
    conversation can go (the API, the admin, a queryset, deleting the user): the
    conversation and what came from it are removed together or not at all.
    """
    services.delete_memories_from_conversation(instance)


@receiver(post_save, sender=Message, dispatch_uid='memory_discard_summary_of_changed_message')
def discard_summary_when_a_covered_message_changes(sender, instance, created, **kwargs):
    """A summary describes messages as they were. If one of them is edited the summary no
    longer matches its source, so it is discarded and regenerated later. New messages (the
    normal case) never affect it: they come after its boundary."""
    if created:
        return
    ConversationSummary.objects.filter(
        conversation_id=instance.conversation_id, messages_covered_to__gte=instance.pk,
    ).delete()

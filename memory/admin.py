from django.contrib import admin

from .models import MemoryEntry, ConversationSummary


@admin.register(MemoryEntry)
class MemoryEntryAdmin(admin.ModelAdmin):
    list_display = [
        'memory_type', 'user', 'short_content', 'verification', 'source_conversation',
        'last_observed_at', 'expires_at',
    ]
    list_filter = ['memory_type', 'is_user_verified']
    search_fields = ['content', 'user__email']
    # Set by the server only. An entry added here is "unchecked", so it is never sent to
    # the model: nothing can be given the server's verification by hand.
    readonly_fields = [
        'verification', 'evidence_checked_at', 'content_key', 'last_observed_at',
        'source_conversation', 'source_message', 'superseded_by',
    ]

    @admin.display(description='Content')
    def short_content(self, obj):
        return obj.content[:80] + '...' if len(obj.content) > 80 else obj.content


@admin.register(ConversationSummary)
class ConversationSummaryAdmin(admin.ModelAdmin):
    list_display = [
        'conversation', 'messages_covered_from', 'messages_covered_to', 'message_count',
        'updated_at',
    ]
    readonly_fields = ['messages_covered_from', 'messages_covered_to', 'message_count']

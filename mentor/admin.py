from django.contrib import admin

from .models import Conversation, Message, Proposal

HIDDEN_TRANSCRIPT = '[hidden: onboarding conversation]'


def _is_onboarding(message) -> bool:
    return message.conversation.purpose == Conversation.Purpose.ONBOARDING


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = ['user', 'purpose', 'is_active', 'started_at', 'last_message_at']
    list_filter = ['purpose', 'is_active']
    search_fields = ['user__email']


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    """Onboarding transcripts hold the questionnaire answers word for word, so staff see who
    and when but never what: the same rule as for the answers themselves."""

    list_display = ['conversation', 'role', 'short_content', 'created_at']
    list_filter = ['role']
    list_select_related = ['conversation']

    @admin.display(description='Content')
    def short_content(self, obj):
        if _is_onboarding(obj):
            return HIDDEN_TRANSCRIPT
        return obj.content[:80] + '...' if len(obj.content) > 80 else obj.content

    @admin.display(description='Content')
    def hidden_content(self, obj):
        return HIDDEN_TRANSCRIPT

    def get_exclude(self, request, obj=None):
        if obj is not None and _is_onboarding(obj):
            return ['content', 'tool_calls', 'tool_results']
        return super().get_exclude(request, obj)

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj is not None and _is_onboarding(obj):
            fields.append('hidden_content')
        return fields


@admin.register(Proposal)
class ProposalAdmin(admin.ModelAdmin):
    list_display = ['user', 'proposal_type', 'status', 'created_at', 'resolved_at']
    list_filter = ['proposal_type', 'status']
    search_fields = ['user__email']

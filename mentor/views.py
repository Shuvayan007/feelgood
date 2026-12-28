import logging

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.shortcuts import render, get_object_or_404
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework import status
from rest_framework.generics import DestroyAPIView, ListAPIView
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core.llm import ProviderError

from . import turns
from .limits import limit
from .models import ChatTurn, Conversation, Message, Proposal
from .serializers import ConversationSerializer, MessageSerializer, ProposalSerializer
from .services import (
    CHECK_IN_PROMPT, CreationKeyReused, create_conversation, is_valid_creation_key,
)

from .orchestrator import DEFAULT_REPLY, MentorOrchestrator

logger = logging.getLogger(__name__)

# Purposes a client may ask for. Onboarding chats are only ever created by the onboarding
# service, which keeps them to one per user and ties them to the questionnaire.
CREATABLE_PURPOSES = {
    Conversation.Purpose.GENERAL, Conversation.Purpose.CHECK_IN, Conversation.Purpose.PLANNING,
}

# Seconds a client is told to wait before checking on a turn that is still in flight.
RETRY_AFTER_SECONDS = 3

# ── API Views ────────────────────────────────────────────────────


def _error(detail, code, http_status, **extra):
    return Response({'detail': detail, 'code': code, **extra}, status=http_status)


def _creation_key(request, *, required=False):
    """Return (key, error_response). The key makes a creation request idempotent."""
    data = request.data if isinstance(request.data, dict) else {}
    key = data.get('creation_key')
    if key is None:
        if required:
            return None, Response(
                {'detail': 'creation_key is required.', 'code': 'invalid_request'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return None, None
    if not is_valid_creation_key(key):
        return None, Response(
            {
                'detail': 'creation_key must be 8-64 characters of A-Z a-z 0-9 _ -.',
                'code': 'invalid_request',
            },
            status=status.HTTP_400_BAD_REQUEST,
        )
    return key, None


def _key_reused():
    return Response(
        {
            'detail': 'This creation_key was already used for a different kind of conversation.',
            'code': 'creation_key_reused',
        },
        status=status.HTTP_409_CONFLICT,
    )


def _message_content(data):
    """Return (content, error_response): the user's message, validated."""
    content = data.get('content')
    if not isinstance(content, str) or not content.strip():
        return None, _error('Message content is required.', 'invalid_request', 400)
    content = content.strip()
    maximum = limit('message_max_chars')
    if len(content) > maximum:
        return None, _error(
            f'Messages can be up to {maximum} characters.', 'message_too_long', 400,
            max_length=maximum,
        )
    return content, None


def _turn_key(data):
    """Return (key, error_response). The key makes a send safe to repeat; it is optional."""
    key = data.get('turn_key')
    if key is None:
        return None, None
    if not turns.is_valid_turn_key(key):
        return None, _error(
            'turn_key must be 8-64 characters of A-Z a-z 0-9 _ -.', 'invalid_request', 400,
        )
    return key, None


def _conversation_id(data):
    """Return (id or None, error_response)."""
    value = data.get('conversation_id')
    if value is None or value == '':
        return None, None
    if isinstance(value, int) and not isinstance(value, bool):
        return value, None
    if isinstance(value, str) and value.isdigit() and len(value) <= 18:
        return int(value), None
    return None, _error('conversation_id must be a number.', 'invalid_request', 400)


def _turn_refused(error, http_status=status.HTTP_409_CONFLICT):
    """The turn was not started: say why, and whether waiting and trying again will help."""
    in_progress = isinstance(error, turns.TurnInProgress)
    response = _error(error.message, error.code, http_status, retryable=in_progress)
    if in_progress:
        response['Retry-After'] = str(RETRY_AFTER_SECONDS)
    return response


class ChatView(APIView):
    """POST one turn of a conversation: the user's message, and the mentor's reply.

    ``{"content": "...", "conversation_id": 12, "turn_key": "<client-generated>"}``. The
    ``turn_key`` is what makes this safe to repeat (see ``mentor.turns``): the same key never
    makes a second message or a second reply, a finished turn is replayed from storage, and a
    failed one is retried in place. Without a key the turn is still serialised and recorded
    but cannot be retried by name. A provider failure is a ``502`` with ``retryable: true``:
    the user's message is kept and nothing is made up in place of a reply.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else None
        if data is None:
            return _error('Send a JSON object.', 'invalid_request', 400)
        content, error = _message_content(data)
        if error:
            return error
        key, error = _turn_key(data)
        if error:
            return error
        conversation_id, error = _conversation_id(data)
        if error:
            return error

        if conversation_id:
            conversation = get_object_or_404(
                Conversation, id=conversation_id, user=request.user
            )
        else:
            # Kept for API clients. Prefer POST /api/mentor/conversations/, which creates the
            # conversation (and its greeting) separately and idempotently.
            creation_key, error = _creation_key(request)
            if error:
                return error
            try:
                conversation, _ = create_conversation(
                    request.user, Conversation.Purpose.GENERAL, creation_key=creation_key,
                )
            except CreationKeyReused:
                return _key_reused()
        if conversation.purpose == Conversation.Purpose.ONBOARDING:
            return _error(
                'This is your onboarding conversation, which is kept as a record. Start a new '
                'conversation to chat with your mentor.',
                'conversation_read_only', status.HTTP_409_CONFLICT,
            )

        try:
            begun = turns.begin(conversation, key, content=content)
        except (turns.TurnInProgress, turns.TurnKeyReused, turns.TurnSuperseded) as refused:
            return _turn_refused(refused)
        except Conversation.DoesNotExist:
            return _error('That conversation no longer exists.', 'conversation_gone', 404)
        if begun.replay:
            return Response(self._payload(conversation, begun.turn, replayed=True))
        return self._answer(request, conversation, begun, content)

    def _answer(self, request, conversation, begun, content):
        """Ask the mentor and save the reply. No database transaction is open around the
        provider call: ``begin`` and ``finish_reply`` are short ones on either side of it."""
        turn, user_message = begun.turn, begun.turn.user_message
        orchestrator = MentorOrchestrator(user=request.user)
        try:
            # The message was just saved; the orchestrator builds the history from what came
            # before it and adds the message itself, so the model sees this turn exactly once.
            result = orchestrator.process_message(
                message=content, conversation_id=conversation.id, message_id=user_message.id,
            )
        except ProviderError:
            turns.fail(turn, begun.attempt, turns.PROVIDER_UNAVAILABLE)
            return self._failed(
                conversation, turn, 'provider_unavailable', status.HTTP_502_BAD_GATEWAY,
                "I couldn't get a reply just now. Your message is saved: try again in a moment.",
            )
        except Exception as error:
            # Never the message or the error text: only what kind of failure it was.
            turns.fail(turn, begun.attempt, turns.INTERNAL_ERROR)
            logger.error('chat.turn.error error=%s', type(error).__name__)
            if settings.DEBUG:
                logger.exception('chat.turn.error (shown in development only)')
            return self._failed(
                conversation, turn, 'internal_error', status.HTTP_500_INTERNAL_SERVER_ERROR,
                'Something went wrong on our side. Your message is saved: try again in a moment.',
            )
        text = result.get('response') if isinstance(result, dict) else None
        if not isinstance(text, str) or not text.strip():
            text = DEFAULT_REPLY

        reply = turns.finish_reply(turn, begun.attempt, text)
        if reply is None:
            return self._taken_over(conversation, turn)
        turn.refresh_from_db()
        # Remembering and summarising happen after the reply is saved and never affect it.
        # A safety notice is not mined: the message is not sent to the provider again.
        if not (isinstance(result, dict) and result.get('safety')):
            orchestrator.after_turn(conversation_id=conversation.id, message_id=user_message.id)
        return Response(
            self._payload(conversation, turn, reply=reply), status=status.HTTP_201_CREATED,
        )

    @staticmethod
    def _payload(conversation, turn, *, reply=None, replayed=False):
        reply = reply or turn.assistant_message
        return {
            'conversation_id': conversation.id,
            'message': MessageSerializer(reply).data,
            'user_message': MessageSerializer(turn.user_message).data if turn.user_message_id else None,
            'turn': turns.describe(turn),
            'replayed': replayed,
        }

    @staticmethod
    def _failed(conversation, turn, code, http_status, detail):
        turn.refresh_from_db()
        return _error(
            detail, code, http_status, retryable=True, conversation_id=conversation.id,
            turn=turns.describe(turn),
            user_message=MessageSerializer(turn.user_message).data,
        )

    def _taken_over(self, conversation, turn):
        """This attempt no longer owns the turn: the conversation was deleted, or a retry
        took over while this request was still waiting for the provider."""
        current = (
            ChatTurn.objects.filter(pk=turn.pk)
            .select_related('user_message', 'assistant_message').first()
        )
        if current is None:
            return _error('That conversation no longer exists.', 'conversation_gone', 404)
        if current.status == ChatTurn.Status.COMPLETED and current.assistant_message_id:
            return Response(self._payload(conversation, current, replayed=True))
        return _turn_refused(turns.TurnInProgress())


class ChatTurnView(APIView):
    """GET how a turn is doing, for a client that lost the response to its send (a timeout, a
    dropped connection, a reload): it can find out whether the reply exists instead of
    guessing, and retry only if it has to."""

    permission_classes = [IsAuthenticated]

    def get(self, request, conversation_id, key):
        conversation = get_object_or_404(Conversation, id=conversation_id, user=request.user)
        if not turns.is_valid_turn_key(key):
            return _error('No such turn.', 'not_found', 404)
        turns.recover_interrupted(conversation)
        turn = get_object_or_404(
            ChatTurn.objects.select_related('user_message', 'assistant_message'),
            conversation=conversation, client_key=key,
        )
        return Response({
            'conversation_id': conversation.id,
            'turn': turns.describe(turn),
            'user_message': MessageSerializer(turn.user_message).data if turn.user_message_id else None,
            'message': MessageSerializer(turn.assistant_message).data if turn.assistant_message_id else None,
        })


class CheckInView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        key, error = _creation_key(request)
        if error:
            return error
        try:
            conversation, created = create_conversation(
                request.user, Conversation.Purpose.CHECK_IN, creation_key=key,
                follow_ups=[CHECK_IN_PROMPT],
            )
        except CreationKeyReused:
            return _key_reused()
        messages = list(conversation.messages.all())
        return Response({
            'conversation_id': conversation.id,
            'created': created,
            # The greeting comes first; the check-in prompt is the message after it.
            'message': MessageSerializer(messages[-1]).data,
            'messages': MessageSerializer(messages, many=True).data,
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class ConversationListView(ListAPIView):
    serializer_class = ConversationSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Conversation.objects.filter(user=self.request.user)

    def post(self, request):
        """Explicitly start a conversation. Idempotent: the same ``creation_key`` always
        returns the same conversation, so retries and double clicks cannot duplicate it or
        its greeting."""
        key, error = _creation_key(request, required=True)
        if error:
            return error
        data = request.data if isinstance(request.data, dict) else {}
        purpose = data.get('purpose', Conversation.Purpose.GENERAL)
        if not isinstance(purpose, str) or purpose not in CREATABLE_PURPOSES:
            return Response(
                {
                    'detail': 'purpose must be one of: general, check_in, planning.',
                    'code': 'invalid_request',
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        follow_ups = [CHECK_IN_PROMPT] if purpose == Conversation.Purpose.CHECK_IN else []
        try:
            conversation, created = create_conversation(
                request.user, purpose, creation_key=key, follow_ups=follow_ups,
            )
        except CreationKeyReused:
            return _key_reused()
        return Response({
            'conversation_id': conversation.id,
            'purpose': conversation.purpose,
            'created': created,
            'messages': MessageSerializer(conversation.messages.all(), many=True).data,
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


class ConversationDeleteView(DestroyAPIView):
    permission_classes = [IsAuthenticated]
    lookup_url_kwarg = 'conversation_id'

    def get_queryset(self):
        return Conversation.objects.filter(user=self.request.user)

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except Exception as error:
            # An operational signal (never the conversation's content): deletion is all or
            # nothing, so a failure here means nothing was removed.
            logger.error('chat.conversation.delete_failed error=%s', type(error).__name__)
            raise


class ConversationMessageView(ListAPIView):
    serializer_class = MessageSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        conversation = get_object_or_404(
            Conversation,
            id=self.kwargs['conversation_id'],
            user=self.request.user,
        )
        return Message.objects.filter(conversation=conversation)


class ProposalListView(ListAPIView):
    serializer_class = ProposalSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Proposal.objects.filter(
            user=self.request.user, status=Proposal.Status.PENDING
        )


class ProposalApproveView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        proposal = get_object_or_404(Proposal, pk=pk, user=request.user)
        if proposal.status != Proposal.Status.PENDING:
            return Response(
                {'detail': 'Proposal is no longer pending.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        proposal.status = Proposal.Status.APPROVED
        proposal.resolved_at = timezone.now()
        proposal.save()
        return Response(ProposalSerializer(proposal).data)


class ProposalRejectView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        proposal = get_object_or_404(Proposal, pk=pk, user=request.user)
        if proposal.status != Proposal.Status.PENDING:
            return Response(
                {'detail': 'Proposal is no longer pending.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        proposal.status = Proposal.Status.REJECTED
        proposal.resolved_at = timezone.now()
        proposal.save()
        return Response(ProposalSerializer(proposal).data)


# ── Frontend Views ───────────────────────────────────────────────


@login_required
@ensure_csrf_cookie
def chat_view(request, conversation_id=None):
    # The counts feed the delete confirmation: what removing a conversation takes with it.
    conversations = (
        Conversation.objects.filter(user=request.user)
        .annotate(
            message_total=Count('messages', distinct=True),
            memory_total=Count('extracted_memories', distinct=True),
            proposal_total=Count('proposal', distinct=True),
        )
        .order_by('-last_message_at')
    )
    chat_messages = []
    current_conversation = None
    open_turn = None

    if conversation_id:
        current_conversation = get_object_or_404(
            Conversation, id=conversation_id, user=request.user
        )
        chat_messages = current_conversation.messages.order_by('created_at', 'id')
        # A message that has no reply yet (still being answered, or it failed): the page
        # says so and offers the retry, so a reload or a new device does not lose it. The
        # onboarding record has none: its turns are not sent from here.
        if current_conversation.purpose != Conversation.Purpose.ONBOARDING:
            turns.recover_interrupted(current_conversation)
            open_turn = turns.unfinished(current_conversation)

    # Not named "messages": that would shadow Django's messages framework,
    # which base.html renders as alert banners.
    return render(request, 'mentor/chat.html', {
        'conversations': conversations,
        'conversation': current_conversation,
        'chat_messages': chat_messages,
        'open_turn': open_turn,
        # The onboarding conversation is kept as a record; chat happens in new conversations.
        'read_only': bool(
            current_conversation and current_conversation.purpose == Conversation.Purpose.ONBOARDING
        ),
        'max_message_chars': limit('message_max_chars'),
    })

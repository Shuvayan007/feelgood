"""Thin HTTP layer over ``ProfileService``. All rules live in the service.

Every endpoint is authenticated and user-scoped by construction: there is no user id in
any URL or payload. Responses are marked ``no-store`` because they contain personal data.
Errors use ``{"detail", "code", ...}`` with these statuses: 400 invalid request or value,
403 eligibility not confirmed / under 18, 404 unknown question or section, 409 state
conflict or onboarding not yet completable, 502 the language model could not be used.
"""
from rest_framework import status as http
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import catalog as catalog_registry
from .chat import OnboardingChat
from .contract import build_profile_contract
from .conversation import active_conversation
from .errors import ConversationRequired, Ineligible, OnboardingError, StateConflict
from .messages import ELIGIBILITY_MESSAGES
from .models import ProfileAnswer
from .services import UNDERAGE, ProfileService

_TRUE = {'1', 'true', 'yes'}
_ANSWER_STATUSES = {'confirmed', 'skipped', 'declined', 'unknown'}


class OnboardingAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response['Cache-Control'] = 'no-store'
        return response

    def handle_exception(self, exc):
        if isinstance(exc, OnboardingError):
            return Response(exc.as_payload(), status=exc.http_status)
        return super().handle_exception(exc)

    @staticmethod
    def bad_request(message):
        return Response({'detail': message, 'code': 'invalid_request'}, status=http.HTTP_400_BAD_REQUEST)

    @staticmethod
    def payload(request):
        return request.data if isinstance(request.data, dict) else None


def _progress(service, **extra):
    state = service.state()
    return {
        **extra, 'progress': state['progress'], 'resume': state['resume'], 'complete': state['complete'],
    }


class ProfileContractView(OnboardingAPIView):
    """GET /api/profile/v1/ - the versioned read contract for other applications."""

    def get(self, request):
        include = request.query_params.get('include_sensitive', '').lower() in _TRUE
        return Response(build_profile_contract(request.user, include_sensitive=include))


class QuestionnaireView(OnboardingAPIView):
    """GET - the current question catalog: sections, wording, types, units and rules."""

    def get(self, request):
        return Response(catalog_registry.get_catalog().describe())


class StateView(OnboardingAPIView):
    """GET - section progress, where to resume, and what blocks completion."""

    def get(self, request):
        return Response(ProfileService(request.user).state())


class ReviewView(OnboardingAPIView):
    """GET - every answer and suggestion, with the digest to send back to confirm them."""

    def get(self, request):
        return Response(ProfileService(request.user).review())


class AnswerView(OnboardingAPIView):
    """PUT records an answer; DELETE removes the value (question becomes unanswered)."""

    def put(self, request, field_id):
        data = self.payload(request)
        if data is None:
            return self.bad_request('Send a JSON object.')
        answer_status = data.get('status')
        if not isinstance(answer_status, str) or answer_status not in _ANSWER_STATUSES:
            return self.bad_request('status must be one of: confirmed, skipped, declined, unknown.')
        service = ProfileService(request.user)
        source = service.default_source()
        if answer_status == 'confirmed':
            if 'value' not in data:
                return self.bad_request('A confirmed answer needs a value.')
            row = service.answer(field_id, data['value'], unit=data.get('unit'), source=source)
        else:
            if data.get('value') is not None or data.get('unit') is not None:
                return self.bad_request('Only a confirmed answer can carry a value.')
            action = {'skipped': service.skip, 'declined': service.decline}.get(answer_status)
            row = action(field_id, source=source) if action else service.clear(field_id, source=source)
        return Response(self._summary(service, field_id, row))

    def delete(self, request, field_id):
        service = ProfileService(request.user)
        row = service.clear(field_id, source=service.default_source())
        return Response(self._summary(service, field_id, row))

    @staticmethod
    def _summary(service, field_id, row):
        confirmed = row is not None and row.status == ProfileAnswer.Status.CONFIRMED
        return _progress(
            service,
            field_id=field_id,
            status=row.status if row is not None else 'unknown',
            value=row.value if confirmed else None,
            unit=(row.unit or None) if confirmed else None,
        )


class SectionResolveView(OnboardingAPIView):
    """POST - skip or decline every unresolved optional question in a section."""

    action = None  # 'skip' or 'decline'

    def post(self, request, section_id):
        service = ProfileService(request.user)
        method = service.skip_section if self.action == 'skip' else service.decline_section
        affected = method(section_id)
        return Response(_progress(
            service, section=section_id, status='skipped' if self.action == 'skip' else 'declined',
            affected=affected,
        ))


class DraftConfirmView(OnboardingAPIView):
    """POST - accept a suggested value, making it the confirmed answer."""

    def post(self, request, field_id):
        service = ProfileService(request.user)
        row = service.confirm_draft(field_id)
        return Response(AnswerView._summary(service, field_id, row))


class DraftView(OnboardingAPIView):
    """DELETE - discard a suggested value."""

    def delete(self, request, field_id):
        ProfileService(request.user).discard_draft(field_id)
        return Response(status=http.HTTP_204_NO_CONTENT)


class CompleteView(OnboardingAPIView):
    """POST {"review_digest": "..."} - confirm the reviewed answers and finish onboarding."""

    def post(self, request):
        data = self.payload(request)
        if data is None:
            return self.bad_request('Send a JSON object.')
        service = ProfileService(request.user)
        service.complete(data.get('review_digest'))
        return Response(service.state())


class ConversationView(OnboardingAPIView):
    """The onboarding conversation.

    GET never creates anything: it returns the conversation so far, or a state with
    ``conversation_id: null`` when none has been started. POST is the explicit, idempotent
    way to start it: the first call creates the conversation (persisted greeting plus the
    first question, 201); every later call, including a retry or a concurrent one, returns
    that same conversation unchanged (200).
    """

    def get(self, request):
        conversation = active_conversation(request.user)
        if conversation is None:
            return Response(OnboardingChat.idle_state(request.user))
        return Response(OnboardingChat(request.user, conversation).state())

    def post(self, request):
        chat, created = OnboardingChat.start(request.user)
        return Response(
            {**chat.state(), 'created': created},
            status=http.HTTP_201_CREATED if created else http.HTTP_200_OK,
        )

    def delete(self, request):
        """Delete the live onboarding conversation and the unconfirmed suggestions that came
        from it. Confirmed answers and progress are kept, and the next POST starts a fresh
        conversation at the first unanswered question. Deleting nothing is not an error."""
        service = ProfileService(request.user)
        with service.locked():
            conversation = active_conversation(request.user)
            if conversation is not None:
                conversation.delete()
        return Response(status=http.HTTP_204_NO_CONTENT)


class ChatView(OnboardingAPIView):
    """POST one turn of the onboarding conversation.

    ``{"action": "message", "text": "..."}`` is free text. The other actions are explicit
    choices: ``answer`` (``field_id``, ``value``, optional ``unit``), ``skip``, ``decline``,
    ``skip_section``, ``decline_section``, ``back``, ``next``, ``review`` and ``eligibility``
    (``adult`` true or false). The reply carries the two new messages and what to offer next.
    Nothing here confirms an answer: suggestions only become canonical at review.
    """

    def post(self, request):
        conversation = active_conversation(request.user)
        if conversation is None:
            service = ProfileService(request.user)
            if service.is_onboarded():
                raise StateConflict('Onboarding is already complete.')
            if service.eligibility() == UNDERAGE:
                # Their chat was deleted with their answers; there is nothing to continue.
                raise Ineligible(ELIGIBILITY_MESSAGES['underage'], eligibility=UNDERAGE)
            raise ConversationRequired(
                'Start the onboarding conversation first (POST /api/onboarding/conversation/).'
            )
        return Response(OnboardingChat(request.user, conversation).handle(self.payload(request)))

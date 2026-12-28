"""Errors raised by the profile service.

Messages never include the value a user submitted: answers can be sensitive and
error text ends up in API responses, logs and monitoring.
"""


class OnboardingError(Exception):
    code = 'onboarding_error'
    http_status = 400

    def __init__(self, message, *, field_id=None, **extra):
        super().__init__(message)
        self.message = message
        self.field_id = field_id
        self.extra = extra

    def as_payload(self):
        payload = {'detail': self.message, 'code': self.code}
        if self.field_id:
            payload['field_id'] = self.field_id
        payload.update(self.extra)
        return payload


class UnknownField(OnboardingError):
    code = 'unknown_field'
    http_status = 404


class UnknownSection(OnboardingError):
    code = 'unknown_section'
    http_status = 404


class ValidationFailed(OnboardingError):
    """The value is not acceptable for the question; `reason` says why."""

    code = 'invalid_value'
    http_status = 400

    def __init__(self, message, *, field_id=None, reason='invalid', **extra):
        super().__init__(message, field_id=field_id, reason=reason, **extra)


class NotAllowed(OnboardingError):
    """The operation is not permitted for this question (e.g. skipping a required one)."""

    code = 'not_allowed'
    http_status = 400


class StateConflict(OnboardingError):
    """The operation conflicts with the current state of the answer or session."""

    code = 'state_conflict'
    http_status = 409


class EligibilityRequired(OnboardingError):
    code = 'eligibility_required'
    http_status = 403


class Ineligible(OnboardingError):
    code = 'ineligible'
    http_status = 403


class ReviewRequired(OnboardingError):
    code = 'review_required'
    http_status = 400


class ReviewMismatch(OnboardingError):
    code = 'review_mismatch'
    http_status = 409


class CompletionBlocked(OnboardingError):
    code = 'onboarding_incomplete'
    http_status = 409


class ProfileEditRejected(OnboardingError):
    """One or more legacy profile fields could not be applied; ``errors`` maps field -> reason."""

    code = 'profile_edit_rejected'
    http_status = 400


class BadTurn(OnboardingError):
    """The chat request is malformed or asks for something the conversation cannot do."""

    code = 'invalid_turn'
    http_status = 400


class TurnConflict(OnboardingError):
    """The conversation is no longer at the question the request was made for."""

    code = 'turn_conflict'
    http_status = 409


class TurnInProgress(OnboardingError):
    """Another turn of this conversation is still being handled (or this one already is):
    turns are served one at a time. Nothing was applied; check the conversation and go on."""

    code = 'turn_in_progress'
    http_status = 409


class ConversationRequired(OnboardingError):
    """There is no onboarding conversation yet; starting one is an explicit POST."""

    code = 'conversation_required'
    http_status = 409


class ProviderUnavailable(OnboardingError):
    """The language model could not be used. Nothing was saved and nothing was invented."""

    code = 'provider_unavailable'
    http_status = 502

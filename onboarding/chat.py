"""The onboarding conversation, one turn at a time.

The server owns the state machine (``planner``) and every question and notice; the language
model is used for exactly two optional things: reading a free-text reply into *candidate*
answers (``extraction``) and writing a short acknowledgement in front of the next question.

What can change stored state, and how:

* a free-text reply or a button answer becomes a **suggestion** (a draft linked to this
  conversation). It only becomes a confirmed answer when the user confirms the review;
* skipping or declining a question, and the adult-eligibility answer, only ever come from
  an explicit action (a button, or a few literal phrases matched by the server). The model
  can neither make those decisions nor see the eligibility question;
* a provider failure saves nothing and writes no assistant message.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Any

from django.db import DatabaseError, transaction
from django.utils import timezone

from mentor import turns
from mentor.models import Conversation, Message

from . import extraction, llm, messages as copy
from .catalog.schema import ELIGIBILITY_FIELD, Field, Requirement
from .conversation import active_conversation, start_or_resume
from .display import format_value
from .errors import (
    BadTurn, Ineligible, NotAllowed, OnboardingError, ProviderUnavailable, StateConflict,
    TurnConflict, TurnInProgress, ValidationFailed,
)
from .messages import ELIGIBILITY_MESSAGES
from .planner import Planner, Step
from .services import ADULT, UNDERAGE, ProfileService, Source

logger = logging.getLogger(__name__)

ACTIONS = frozenset({
    'message', 'answer', 'skip', 'decline', 'back', 'next', 'skip_section', 'decline_section',
    'eligibility', 'review',
})
MAX_TEXT = 1000
MAX_TRANSCRIPT = 500
LEAD_IN_TIMEOUT_SECONDS = 8

# Literal phrases the server treats as an explicit action. Matching is exact (after
# normalising case and punctuation), so a sentence that merely mentions one of these words
# is read as an answer instead.
_PHRASES = {
    'skip': {'skip', 'skip this', 'skip it', 'skip question', 'skip this question', 'pass',
             'not now'},
    'decline': {'prefer not to say', 'i prefer not to say', 'rather not say',
                "i'd rather not say", 'i would rather not say', 'prefer not to answer',
                'i prefer not to answer', 'no comment'},
    'back': {'back', 'go back', 'previous', 'previous question'},
    'next': {'next', 'continue', 'keep', 'keep it', 'keep this', 'keep that', 'keep my answer'},
    'review': {'review', 'review answers', 'review my answers', 'show my answers'},
}


@dataclass(frozen=True)
class Turn:
    kind: str
    text: str = ''
    field_id: str | None = None
    section_id: str | None = None
    value: Any = None
    unit: str | None = None
    adult: bool | None = None
    # The client's idempotency key for this turn (see mentor.turns).
    key: str | None = None


def _clean_text(text: str) -> str:
    """Control characters become spaces, then whitespace is collapsed."""
    text = ''.join(' ' if unicodedata.category(ch) == 'Cc' else ch for ch in text)
    return ' '.join(text.split())


def _shown_field(payload) -> str | None:
    """The question the client was showing, when it says so."""
    field_id = payload.get('field_id')
    if field_id is None:
        return None
    if not isinstance(field_id, str) or not field_id:
        raise BadTurn('field_id must be a string.')
    return field_id


def _turn_key(payload) -> str | None:
    """The client's idempotency key for the turn, when it sends one."""
    key = payload.get('turn_key')
    if key is None:
        return None
    if not turns.is_valid_turn_key(key):
        raise BadTurn('turn_key must be 8-64 characters of A-Z a-z 0-9 _ -.')
    return key


def parse_turn(payload) -> Turn:
    if not isinstance(payload, dict):
        raise BadTurn('Send a JSON object.')
    return replace(_parse_turn(payload), key=_turn_key(payload))


def _parse_turn(payload) -> Turn:
    action = payload.get('action', 'message')
    if action not in ACTIONS:
        raise BadTurn('Unknown action.')
    if action == 'message':
        text = payload.get('text')
        if not isinstance(text, str) or not _clean_text(text):
            raise BadTurn('Write a message first.')
        text = _clean_text(text)
        if len(text) > MAX_TEXT:
            raise BadTurn(f'Messages can be up to {MAX_TEXT} characters.')
        return Turn('message', text=text, field_id=_shown_field(payload))
    if action == 'answer':
        field_id, unit = payload.get('field_id'), payload.get('unit')
        if not isinstance(field_id, str) or 'value' not in payload:
            raise BadTurn('An answer needs a field_id and a value.')
        if unit is not None and not isinstance(unit, str):
            raise BadTurn('unit must be a string.')
        return Turn('answer', field_id=field_id, value=payload['value'], unit=unit)
    if action == 'eligibility':
        adult = payload.get('adult')
        if not isinstance(adult, bool):
            raise BadTurn('adult must be true or false.')
        return Turn('eligibility', adult=adult)
    # Skipping or declining changes what is stored, so it has to say which question or
    # section the person was looking at: another window may have moved the conversation on.
    if action in ('skip', 'decline'):
        field_id = _shown_field(payload)
        if field_id is None:
            raise BadTurn('Say which question this is for (field_id).')
        return Turn(action, field_id=field_id)
    if action in ('skip_section', 'decline_section'):
        section_id = payload.get('section_id')
        if not isinstance(section_id, str) or not section_id:
            raise BadTurn('Say which section this is for (section_id).')
        return Turn(action, section_id=section_id)
    if action in ('back', 'next'):
        return Turn(action, field_id=_shown_field(payload))
    return Turn(action)


def match_phrase(text: str) -> str | None:
    normalised = ' '.join(re.sub(r"[^a-z' ]+", ' ', text.lower().replace('\u2019', "'")).split())
    for action, phrases in _PHRASES.items():
        if normalised in phrases:
            return action
    return None


# ── wording the server composes ─────────────────────────────────

def short_label(field: Field) -> str:
    return field.id.split('.', 1)[1].replace('_', ' ')


def section_intro(planner: Planner, field: Field) -> str:
    section = planner.catalog.section(field.section)
    index, total = planner.section_position(field)
    text = f'{section.title} ({index} of {total}). {section.summary}'
    asked = [f for f in planner.askable() if f.section == section.id]
    if asked and all(f.is_sensitive for f in asked):
        text += ' ' + copy.ALL_OPTIONAL_NOTE
    return text


def question_block(planner: Planner, step: Step, *, announce: bool) -> str:
    """The server-written part of an assistant message: the question and any notices."""
    if step.kind == 'ineligible':
        return ELIGIBILITY_MESSAGES['underage']
    if step.kind == 'eligibility':
        return f'{step.field.question} {step.field.why}'
    if step.kind == 'review':
        return copy.REVIEW_PROMPT
    if step.kind == 'complete':
        return copy.COMPLETE_TEXT
    field = step.field
    lines = []
    if announce:
        lines.append(section_intro(planner, field))
    lines.append(field.question)
    status = planner.status(field)
    current = planner.current_display(field)
    if status == 'needs_review':
        lines.append(copy.NEEDS_REVIEW_NOTE)
    elif current is not None:
        lines.append(f'Right now I have: {current}.')
    elif status in ('skipped', 'declined'):
        lines.append('You chose to skip this earlier.' if status == 'skipped'
                     else "You told me you'd rather not say this earlier.")
    elif field.is_sensitive and field.can_skip and not announce:
        lines.append(copy.SENSITIVE_NOTE)
    return '\n\n'.join(lines)


def opening_text(planner: Planner) -> str:
    """The first message after the greeting: where the questionnaire starts or resumes."""
    snap = planner.snap
    step = planner.step()
    # "Welcome back" only when there really is saved progress to come back to: a person who
    # deleted their chat early, or who corrected a mistaken "under 18", starts fresh.
    returning = bool(snap.drafts) or any(f != ELIGIBILITY_FIELD for f in snap.answers)
    parts = [copy.OPENING_BACK if returning else copy.OPENING_NEW]
    legacy = sum(1 for d in snap.drafts.values() if d.source == 'legacy_profile')
    if legacy and step.kind in ('eligibility', 'question'):
        parts.append(copy.LEGACY_NOTE.format(
            count='an answer' if legacy == 1 else f'{legacy} answers',
        ))
    parts.append(question_block(planner, step, announce=True))
    return '\n\n'.join(parts)


# ── what happened in a turn ─────────────────────────────────────

@dataclass
class Rejection:
    field_id: str
    reason: str
    message: str


@dataclass
class Outcome:
    kind: str
    saved: list[str] = field(default_factory=list)
    rejected: list[Rejection] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    declined: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    clarifications: list[tuple[str, str]] = field(default_factory=list)
    nothing: bool = False
    navigated: bool = False
    adult: bool | None = None
    tokens: int = 0

    @property
    def changed_answers(self) -> bool:
        return bool(self.saved or self.skipped or self.declined or self.adult is not None)


def _position(step: Step) -> tuple[str, str | None]:
    return step.kind, step.field.id if step.field else None


class OnboardingChat:
    """One user's onboarding conversation."""

    def __init__(self, user, conversation):
        self.user = user
        self.conversation = conversation
        self.service = ProfileService(user)

    # ── starting and reading ────────────────────────────────────

    @classmethod
    def start(cls, user):
        """Start (or resume) the user's one onboarding conversation. Explicit, idempotent."""
        service = ProfileService(user)
        planner = Planner(service)
        if planner.snap.onboarded:
            raise StateConflict('Onboarding is already complete.')
        if planner.snap.eligibility == ADULT and active_conversation(user) is None:
            # A new conversation (the first, or one replacing a deleted chat) begins at the
            # first open question, wherever an earlier chat had got to.
            service.set_position(None)
            planner = Planner(service)
        conversation, created = start_or_resume(user, opening_text(planner))
        return cls(user, conversation), created

    def state(self) -> dict[str, Any]:
        """The conversation and what the client should offer next. Reads only."""
        planner = Planner(self.service)
        step = planner.step()
        return {
            'conversation_id': self.conversation.pk,
            'complete': step.kind == 'complete',
            'ui': planner.describe(step),
            'messages': [self._message_payload(m) for m in self.conversation.messages.all()],
        }

    @staticmethod
    def idle_state(user) -> dict[str, Any]:
        """What the client sees before a conversation has been started. Reads only."""
        planner = Planner(ProfileService(user))
        step = planner.step()
        return {
            'conversation_id': None,
            'complete': step.kind == 'complete',
            'ui': planner.describe(step),
            'messages': [],
        }

    @staticmethod
    def _message_payload(message: Message) -> dict[str, Any]:
        return {
            'id': message.pk, 'role': message.role, 'content': message.content,
            'created_at': message.created_at,
        }

    # ── a turn ──────────────────────────────────────────────────

    def handle(self, payload) -> dict[str, Any]:
        """One turn. The client's ``turn_key`` makes it safe to repeat (``mentor.turns``): the
        same key replays a finished turn instead of applying it twice, and turns are served
        one at a time per conversation. A turn that fails keeps nothing but its record."""
        turn = parse_turn(payload)
        # Said before a turn is recorded: someone who is under 18 has no conversation to
        # record it in (it was deleted with their answers).
        if turn.kind != 'eligibility' and self.service.eligibility() == UNDERAGE:
            raise Ineligible(ELIGIBILITY_MESSAGES['underage'], eligibility=UNDERAGE)
        begun = self._begin(turn)
        if begun.replay:
            return self._replayed(begun.turn)
        try:
            return self._handle(turn, begun)
        except OnboardingError as error:
            turns.fail(begun.turn, begun.attempt, error.code)
            raise
        except Exception:
            turns.fail(begun.turn, begun.attempt, turns.INTERNAL_ERROR)
            raise

    def _begin(self, turn: Turn) -> turns.Begun:
        try:
            return turns.begin(self.conversation, turn.key)
        except turns.TurnInProgress:
            raise TurnInProgress(copy.TURN_IN_PROGRESS) from None
        except (turns.TurnSuperseded, turns.TurnKeyReused):
            raise TurnConflict(copy.MOVED_ON) from None
        except Conversation.DoesNotExist:
            raise TurnConflict(copy.GONE) from None

    def _replayed(self, row) -> dict[str, Any]:
        """The result of a turn that already finished, rebuilt from what was saved with it.
        ``ui`` is where the conversation is *now*, which is what the client should draw."""
        planner = Planner(self.service)
        step = planner.step()
        stored = (row.assistant_message.tool_results or {}).get('onboarding') or {}
        return {
            'conversation_id': self.conversation.pk,
            'complete': step.kind == 'complete',
            'messages': [
                self._message_payload(row.user_message), self._message_payload(row.assistant_message),
            ],
            'ui': planner.describe(step),
            'saved': stored.get('saved', []),
            'rejected': stored.get('rejected', []),
            'replayed': True,
        }

    def _handle(self, turn: Turn, begun: turns.Begun) -> dict[str, Any]:
        before = Planner(self.service)
        step = before.step()
        if step.kind == 'ineligible' and turn.kind != 'eligibility':
            raise Ineligible(ELIGIBILITY_MESSAGES['underage'], eligibility=UNDERAGE)
        # Checked before anything else (including the model call): a stale window must not
        # act on, or spend a model call on, a question it is no longer looking at.
        self._check_shown(turn, step)

        if turn.kind == 'message':
            phrase = match_phrase(turn.text)
            # Skipping and declining only make sense on a question; back, next and review
            # are meaningful at any step.
            if phrase and (step.kind == 'question' or phrase in ('back', 'next', 'review')):
                turn = Turn(phrase, text=turn.text)

        suggestions = None
        if turn.kind == 'message' and step.kind == 'question' and extraction.extractable(step.field):
            suggestions = self._read_reply(before, step, turn.text)

        outcome, after = self._apply(turn, step, suggestions)
        lead_in = self._lead_in(after, outcome)
        next_step = after.step()
        reply = self._compose(after, step, next_step, outcome, lead_in)
        if outcome.adult is False:
            return self._unsaved(turn, before, step, after, next_step, reply)
        return self._persist(turn, before, step, after, next_step, outcome, reply, begun)

    @staticmethod
    def _check_shown(turn: Turn, step: Step) -> None:
        """A turn that names the question or section it was made for only applies while the
        conversation is still there. ``_apply`` then confirms, under the lock, that the
        conversation has not moved since ``step`` was read."""
        if turn.field_id is not None and not (
            step.kind == 'question' and step.field.id == turn.field_id
        ):
            raise TurnConflict(copy.MOVED_ON)
        if turn.section_id is not None and not (
            step.kind == 'question' and step.field.section == turn.section_id
        ):
            raise TurnConflict(copy.MOVED_ON)

    def _read_reply(self, planner: Planner, step: Step, text: str) -> extraction.Extraction:
        """Ask the model for candidate answers. Runs outside any transaction or lock."""
        fields = self._scope(planner, step.field)
        try:
            completion = llm.complete(
                extraction.extraction_messages(asked=step.field.question, user_text=text),
                tools=extraction.build_tools(fields), tool_choice='required', max_tokens=600,
            )
        except llm.ProviderError:
            raise ProviderUnavailable(copy.PROVIDER_UNAVAILABLE) from None
        result = extraction.parse(completion.tool_calls, {f.id for f in fields})
        result.tokens = completion.tokens
        return result

    @staticmethod
    def _scope(planner: Planner, focus: Field) -> list[Field]:
        """Questions the reply may answer: the current one, the rest of its section, and
        anything the user may volunteer. Never eligibility, and never more than needed."""
        scope = [focus]
        for f in planner.askable():
            if f.section == focus.section and f.id != focus.id and not planner.addressed(f):
                scope.append(f)
        for f in planner.catalog.fields:
            if f.requirement is Requirement.VOLUNTEERED and not planner.addressed(f) and f not in scope:
                scope.append(f)
        return [f for f in scope if extraction.extractable(f)]

    def _is_gone(self) -> bool:
        return not Conversation.objects.filter(pk=self.conversation.pk).exists()

    def _apply(self, turn: Turn, step: Step, suggestions):
        """Make the state changes for a turn, under the user's lock, then re-plan."""
        try:
            with self.service.locked():
                if self._is_gone():
                    # Deleted (or the user declared they are under 18) in another window while
                    # the model was reading the reply: there is nothing left to apply this to.
                    raise TurnConflict(copy.GONE)
                planner = Planner(self.service)
                now = planner.step()
                if _position(now) != _position(step):
                    raise TurnConflict(copy.MOVED_ON)
                outcome = Outcome(kind=turn.kind)
                if suggestions is not None:
                    outcome.tokens += suggestions.tokens or 0
                getattr(self, f'_do_{turn.kind}')(turn, planner, now, outcome, suggestions)
                after = Planner(self.service)
                if outcome.changed_answers and after.snap.eligibility == ADULT:
                    # The service points at the next required question; the planner also knows
                    # about the optional "link your existing goals" offer, so it picks the target.
                    target = after.next_unaddressed()
                    self.service.set_position(target.id if target else None)
                    after = Planner(self.service)
        except DatabaseError:
            if Conversation.objects.filter(pk=self.conversation.pk).exists():
                raise  # a real database problem, not a deleted conversation
            # A delete that does not take the user's lock got in after the check above, and a
            # suggestion pointing at the deleted conversation failed when the transaction ended.
            raise TurnConflict(copy.GONE) from None
        return outcome, after

    # ── the actions ─────────────────────────────────────────────

    def _suggest(self, outcome: Outcome, field_id: str, value, unit, *, focus_id: str) -> None:
        try:
            # Answering the question being asked can change an earlier skip or decline;
            # something volunteered about a different question never does.
            self.service.propose_draft(
                field_id, value, unit=unit, conversation=self.conversation,
                replace_resolved=(field_id == focus_id),
            )
            outcome.saved.append(field_id)
        except StateConflict:
            pass  # they chose not to answer that one, so it is left as it is
        except ValidationFailed as error:
            outcome.rejected.append(Rejection(field_id, error.extra.get('reason', 'invalid'), error.message))
        except NotAllowed as error:
            outcome.rejected.append(Rejection(field_id, 'not_allowed', error.message))

    def _do_message(self, turn, planner, step, outcome, suggestions):
        if step.kind == 'eligibility':
            outcome.notes.append(copy.ELIGIBILITY_REMINDER)
        elif step.kind == 'review':
            outcome.notes.append(copy.REVIEW_REMINDER)
        elif step.kind == 'complete':
            outcome.notes.append(copy.COMPLETE_TEXT)
        elif suggestions is None:
            outcome.notes.append(copy.CHOOSE_FROM_OPTIONS)
        else:
            for candidate in suggestions.candidates:
                self._suggest(
                    outcome, candidate.field_id, candidate.value, candidate.unit,
                    focus_id=step.field.id,
                )
            outcome.clarifications = list(suggestions.clarifications)
            outcome.nothing = not (outcome.saved or outcome.rejected or outcome.clarifications)

    def _do_answer(self, turn, planner, step, outcome, suggestions):
        if step.kind != 'question' or turn.field_id != step.field.id:
            raise TurnConflict(copy.MOVED_ON)
        self._suggest(outcome, step.field.id, turn.value, turn.unit, focus_id=step.field.id)

    def _resolve(self, turn, planner, step, outcome, *, decline: bool) -> None:
        if step.kind != 'question':
            raise TurnConflict('There is no question to skip right now.')
        field = step.field
        if not field.can_skip:
            outcome.notes.append(copy.REQUIRED_NOTE)
            return
        try:
            (self.service.decline if decline else self.service.skip)(field.id, source=Source.CHAT)
        except StateConflict:
            outcome.notes.append(copy.ALREADY_ANSWERED)
            return
        (outcome.declined if decline else outcome.skipped).append(field.id)

    def _do_skip(self, turn, planner, step, outcome, suggestions):
        self._resolve(turn, planner, step, outcome, decline=False)

    def _do_decline(self, turn, planner, step, outcome, suggestions):
        self._resolve(turn, planner, step, outcome, decline=True)

    def _resolve_rest(self, planner, step, outcome, *, decline: bool) -> None:
        if step.kind != 'question':
            raise TurnConflict('There is no section to skip right now.')
        targets = planner.unaddressed_skippable(step.field.section)
        for field in targets:
            try:
                (self.service.decline if decline else self.service.skip)(field.id, source=Source.CHAT)
            except StateConflict:
                continue  # keeps a value from an earlier version of the question for review
            (outcome.declined if decline else outcome.skipped).append(field.id)
        if not (outcome.skipped or outcome.declined):
            outcome.notes.append('There is nothing left in this section to skip.')

    def _do_skip_section(self, turn, planner, step, outcome, suggestions):
        self._resolve_rest(planner, step, outcome, decline=False)

    def _do_decline_section(self, turn, planner, step, outcome, suggestions):
        self._resolve_rest(planner, step, outcome, decline=True)

    def _do_back(self, turn, planner, step, outcome, suggestions):
        current = step.field.id if step.kind == 'question' else None
        if step.kind in ('eligibility', 'complete'):
            outcome.notes.append("There's nothing earlier to go back to.")
            return
        target = planner.previous_addressed(current)
        if target is None:
            outcome.notes.append("There's nothing earlier to go back to.")
            return
        self.service.set_position(target.id)
        outcome.navigated = True

    def _do_next(self, turn, planner, step, outcome, suggestions):
        """Keep the answer being revisited and carry on where the conversation left off."""
        if step.kind != 'question':
            outcome.notes.append(copy.REVIEW_REMINDER if step.kind == 'review'
                                 else copy.ELIGIBILITY_REMINDER)
            return
        if not planner.addressed(step.field):
            outcome.notes.append(
                copy.NEXT_NEEDS_ANSWER if step.field.can_skip else copy.REQUIRED_NOTE
            )
            return
        target = planner.next_unaddressed()
        self.service.set_position(target.id if target else None)
        outcome.navigated = True

    def _do_review(self, turn, planner, step, outcome, suggestions):
        outcome.notes.append(
            'You can review your answers at any time with the review button above the chat.'
        )

    def _do_eligibility(self, turn, planner, step, outcome, suggestions):
        if turn.adult and planner.snap.eligibility == ADULT:
            return  # a repeated click: already confirmed
        self.service.answer(ELIGIBILITY_FIELD, turn.adult, source=Source.CHAT)
        outcome.adult = turn.adult

    # ── the reply ───────────────────────────────────────────────

    def _lead_in(self, after: Planner, outcome: Outcome) -> str | None:
        """A short, natural acknowledgement from the model, or ``None`` (the server then
        uses fixed wording). Only used when the user wrote free text, so choosing buttons
        never involves the provider. Only suggestions that were actually saved are described,
        and sensitive values are never passed along."""
        if outcome.kind != 'message' or not outcome.saved:
            return None
        facts = []
        for field_id in outcome.saved:
            field = after.catalog.field(field_id)
            value = after.current_value(field)
            if field.is_sensitive or value is None:
                facts.append(f'{short_label(field)}: (shared; just say it is noted)')
            else:
                facts.append(f'{short_label(field)}: {format_value(field, value)}')
        try:
            completion = llm.complete(
                extraction.lead_in_messages(facts), max_tokens=60, temperature=0.4,
                timeout=LEAD_IN_TIMEOUT_SECONDS, max_retries=0,
            )
        except llm.ProviderError:
            return None  # the acknowledgement is cosmetic; fall back to fixed wording
        outcome.tokens += completion.tokens or 0
        return extraction.clean_lead_in(completion.content, facts)

    @staticmethod
    def _acknowledgement(outcome: Outcome) -> str | None:
        if outcome.adult is True:
            return 'Thanks for confirming.'
        if outcome.saved:
            return "Thanks, I've noted that."
        if outcome.skipped:
            return "No problem, we'll skip that."
        if outcome.declined:
            return "Understood, I won't record anything for that."
        if outcome.navigated:
            return "Sure, let's take another look."
        if outcome.nothing:
            return copy.NOTHING_FOUND
        return None

    @staticmethod
    def _notices(planner: Planner, outcome: Outcome, focus_id: str | None) -> list[str]:
        """Plain notices about what could not be used. The question being asked is not named
        (it is asked again right after); anything else is named briefly."""
        lines = list(outcome.notes)
        for rejection in outcome.rejected:
            if rejection.field_id == focus_id:
                lines.append(f"I couldn't use that. {rejection.message}")
            else:
                label = short_label(planner.catalog.field(rejection.field_id))
                lines.append(f"I couldn't use what you said about {label}. {rejection.message}")
        for field_id, reason in outcome.clarifications:
            text = copy.CLARIFY_TEXT[reason]
            if field_id != focus_id:
                text += f' (about {short_label(planner.catalog.field(field_id))})'
            lines.append(text)
        return lines

    def _compose(self, after: Planner, before: Step, upcoming: Step, outcome: Outcome,
                 lead_in: str | None) -> str:
        parts = []
        ack = lead_in or self._acknowledgement(outcome)
        if ack:
            parts.append(ack)
        focus_id = before.field.id if before.kind == 'question' else None
        parts.extend(self._notices(after, outcome, focus_id))
        if outcome.adult is False:
            parts.append(ELIGIBILITY_MESSAGES['underage'])
        else:
            announce = upcoming.kind == 'question' and (
                before.kind != 'question' or before.field.section != upcoming.field.section
            )
            parts.append(question_block(after, upcoming, announce=announce))
        return '\n\n'.join(p for p in parts if p)

    # ── saving the conversation ─────────────────────────────────

    def _transcript(self, turn: Turn, planner: Planner, step: Step) -> str:
        if turn.kind == 'message':
            return turn.text
        if turn.text:
            return turn.text  # a phrase the user typed, kept as they wrote it
        labels = {
            'skip': 'Skip', 'decline': "I'd rather not say", 'back': 'Go back',
            'next': 'Keep this and continue',
            'skip_section': 'Skip the rest of this section',
            'decline_section': "I'd rather not say for the rest of this section",
            'review': 'Review my answers',
        }
        if turn.kind == 'eligibility':
            return "I'm 18 or older" if turn.adult else "I'm under 18"
        if turn.kind == 'answer':
            try:
                field = planner.catalog.field(turn.field_id)
                text = format_value(
                    field, turn.value, unit=turn.unit, goal_titles=planner.goal_titles(),
                )
            except Exception:  # an odd value still gets an honest, bounded transcript line
                text = 'An answer'
            return text[:MAX_TRANSCRIPT] or 'An answer'
        return labels[turn.kind]

    def _unsaved(self, turn, before, step, after, upcoming, reply) -> dict[str, Any]:
        """The reply to someone who has just said they are under 18. Their onboarding chat
        was deleted along with their answers, so there is nowhere to keep this exchange and
        nothing about it should be kept."""
        now = timezone.now()
        return {
            'conversation_id': None,
            'complete': False,
            'messages': [
                {'id': None, 'role': Message.Role.USER, 'created_at': now,
                 'content': self._transcript(turn, before, step)},
                {'id': None, 'role': Message.Role.ASSISTANT, 'created_at': now, 'content': reply},
            ],
            'ui': after.describe(upcoming),
            'saved': [],
            'rejected': [],
        }

    def _persist(self, turn, before, step, after, upcoming, outcome, reply, begun) -> dict[str, Any]:
        summary = {
            'turn': turn.kind,
            'focus': step.field.id if step.field else None,
            'saved': outcome.saved, 'skipped': outcome.skipped, 'declined': outcome.declined,
            # The message is the fixed wording for the refusal; it never contains the value
            # (see onboarding.errors), so it can be kept to replay the turn faithfully.
            'rejected': [
                {'field_id': r.field_id, 'reason': r.reason, 'message': r.message}
                for r in outcome.rejected
            ],
            'clarify': [{'field_id': f, 'reason': r} for f, r in outcome.clarifications],
        }
        try:
            with transaction.atomic():
                user_message = Message.objects.create(
                    conversation=self.conversation, role=Message.Role.USER,
                    content=self._transcript(turn, before, step),
                )
                assistant_message = Message.objects.create(
                    conversation=self.conversation, role=Message.Role.ASSISTANT, content=reply,
                    tool_results={'onboarding': summary}, tokens_used=outcome.tokens or None,
                )
                # The turn is completed with its messages, or not at all. If another attempt
                # owns the turn by now (this one was written off as interrupted) the
                # transcript is still saved: the answers were already applied.
                turns.complete(
                    begun.turn, begun.attempt, user_message=user_message,
                    assistant_message=assistant_message,
                )
                # auto_now refreshes last_message_at only on save().
                self.conversation.save(update_fields=['last_message_at'])
        except DatabaseError:
            if Conversation.objects.filter(pk=self.conversation.pk).exists():
                raise  # a real database problem, not a deleted conversation
            # The conversation was deleted (or the user declared they are under 18) in
            # another window while this turn was being handled.
            raise TurnConflict(copy.GONE) from None
        return {
            'conversation_id': self.conversation.pk,
            'complete': upcoming.kind == 'complete',
            'messages': [
                self._message_payload(user_message), self._message_payload(assistant_message),
            ],
            'ui': after.describe(upcoming),
            'saved': outcome.saved,
            'rejected': [
                {'field_id': r.field_id, 'reason': r.reason, 'message': r.message}
                for r in outcome.rejected
            ],
        }

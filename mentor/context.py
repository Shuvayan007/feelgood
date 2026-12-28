"""Building what the mentor model actually sees for one reply.

Everything here is bounded and scoped to the signed-in user:

* **History** is the user's own conversation only (looked up by owner, never by id alone),
  ordered by ``(created_at, id)``, and holds only the messages *before* the one being
  answered, so the message being answered is sent exactly once, by the caller. It is cut to a
  message count and a token budget. When a stored summary still matches its source it stands
  in for the older messages: the history then starts right after the summary's boundary, so
  nothing is covered twice, and if messages remain that fit neither (the summary is behind)
  the model is told some earlier messages are not shown.
* **Profile** lines come from the documented profile contract (``GET /api/profile/v1/``) and
  are the *minimum*: confirmed values only, sensitive questions never, and beyond a small core
  only the topics the conversation is about. Free text and tags are screened for health
  detail, and a few health-related options in other questions are withheld. Unknown, skipped
  or declined answers are not mentioned (unknown is not "none"). Stale values are marked.
* **Goals** are the user's active goals, a few lines each (the user's own goal records, sent
  as written, as the goals tool would show them).
* **Memories** are items the server verified against the user's own words, not expired, not
  hidden by a newer statement (``memory.services.select_for_context``).
* Onboarding transcripts contribute nothing: they hold questionnaire answers word for word,
  and the canonical profile is the place for those.

Each part is best-effort: if one fails the reply still happens, without it.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

from core.textutil import estimate_tokens, normalise_text, truncate
from goals.models import Goal
from memory import guards, services as memory_services, summaries
from onboarding.catalog import get_catalog
from onboarding.catalog.schema import ELIGIBILITY_FIELD
from onboarding.contract import GOALS_FIELD, build_profile_contract
from onboarding.display import format_value

from .limits import limit, memory_enabled, summary_enabled
from .models import Conversation, Message

logger = logging.getLogger(__name__)

HISTORY_ROLES = (Message.Role.USER, Message.Role.ASSISTANT)
PER_MESSAGE_OVERHEAD_TOKENS = 4
RECENT_USER_MESSAGES_FOR_TOPICS = 2

# Always offered: how to address and talk to the user, and what they are working towards.
CORE_FIELDS = frozenset({
    'communication.preferred_name', 'communication.language', 'communication.style',
    'communication.timezone',
})
CORE_SECTIONS = frozenset({'goals'})
# Offered only when the conversation is about them.
TOPIC_ORDER = ('schedule', 'activity', 'food', 'habits')
TOPIC_SECTIONS = {
    'schedule': frozenset({'schedule_environment'}),
    'activity': frozenset({'activity'}),
    'food': frozenset({'food'}),
    'habits': frozenset({'habits_barriers'}),
}
TOPIC_EXTRA_FIELDS = {
    'schedule': frozenset({'communication.check_in_frequency'}),
    'activity': frozenset({'body.age_range', 'communication.unit_system'}),
    'food': frozenset({'communication.unit_system'}),
    'habits': frozenset(),
}
# Options that sit inside questions which are not sensitive themselves but say something about
# health. Withheld by name here: the questionnaire is versioned, so a question is not edited
# for this.
HEALTH_OPTIONS = {'habits.barriers': frozenset({'pain_or_injury'})}
TOPIC_PATTERNS = {
    'schedule': re.compile(
        r'\b(schedul\w*|time|times|week\w*|daily|day|days|morning|evening|night|noon|today|'
        r'tomorrow|busy|availab\w*|hours?|minutes?|gym|home|equipment|travel\w*|work\w*|shift|'
        r'commut\w*|check-?in|remind\w*|routine\w*)\b', re.I),
    'activity': re.compile(
        r'\b(workout\w*|exercis\w*|train\w*|run\w*|jog\w*|walk\w*|lift\w*|gym|cardio|strength|'
        r'yoga|swim\w*|cycl\w*|sport\w*|fitness|active|steps|stretch\w*|mobility|recover\w*|'
        r'rest|muscle\w*|endurance|reps?|sets?)\b', re.I),
    'food': re.compile(
        r'\b(eat\w*|food\w*|meal\w*|diet\w*|nutrition\w*|cook\w*|recipe\w*|protein|calorie\w*|'
        r'snack\w*|breakfast|lunch|dinner|vegetarian|vegan|grocer\w*|hungry|crav\w*)\b', re.I),
    'habits': re.compile(
        r'\b(habit\w*|sleep\w*|stress\w*|motivat\w*|barrier\w*|obstacle\w*|consisten\w*|'
        r'routine\w*|procrastinat\w*|discipline|support|streak\w*)\b', re.I),
}


@dataclass(frozen=True)
class ContextBundle:
    profile: tuple[str, ...] = ()
    goals: tuple[str, ...] = ()
    memories: tuple[str, ...] = ()
    summary: str | None = None
    history: tuple[dict, ...] = ()
    # Some earlier messages are in neither the summary nor the history.
    gap: bool = False

    def render(self) -> str:
        """The background sections of the system prompt (empty when there is nothing to say)."""
        parts = []
        if self.profile:
            parts.append('About the user (confirmed by them):\n' + '\n'.join(self.profile))
        if self.goals:
            parts.append('Their active goals:\n' + '\n'.join(self.goals))
        if self.memories:
            parts.append(
                'Remembered from earlier chats (things the user said; they may be out of date, '
                'and if two conflict prefer the more recent):\n' + '\n'.join(self.memories)
            )
        if self.summary:
            parts.append(
                'Earlier in this conversation (a summary of messages not shown below):\n'
                + self.summary
            )
        if self.gap:
            parts.append('Some earlier messages in this conversation are not shown.')
        return '\n\n'.join(parts)


def detect_topics(text: str) -> set[str]:
    return {topic for topic, pattern in TOPIC_PATTERNS.items() if pattern.search(text or '')}


class ContextBuilder:
    def __init__(self, user, conversation_id=None, *, message_id=None, message_text='', now=None):
        self.user = user
        self.conversation_id = conversation_id
        self.message_id = message_id
        self.message_text = message_text or ''
        self.now = now or timezone.now()

    def build(self) -> ContextBundle:
        conversation = self._best_effort('conversation', None, self._conversation)
        summary, history, gap = self._best_effort(
            'history', (None, (), False), self._history, conversation
        )
        topics = detect_topics(' '.join([
            self.message_text,
            *[m['content'] for m in history if m['role'] == Message.Role.USER][
                -RECENT_USER_MESSAGES_FOR_TOPICS:
            ],
        ]))
        return ContextBundle(
            profile=self._best_effort('profile', (), self._profile_lines, topics),
            goals=self._best_effort('goals', (), self._goal_lines),
            memories=self._best_effort('memories', (), self._memory_lines),
            summary=summary, history=history, gap=gap,
        )

    # ── plumbing ────────────────────────────────────────────────

    def _best_effort(self, part, default, fn, *args):
        """Run one part of the context; a failure costs that part, never the reply. The
        savepoint keeps a failed query from poisoning a surrounding transaction."""
        try:
            with transaction.atomic():
                return fn(*args)
        except Exception as error:
            logger.warning('mentor.context.partial part=%s error=%s', part, type(error).__name__)
            return default

    def _conversation(self):
        """The conversation, only if it is this user's."""
        if not self.conversation_id:
            return None
        return Conversation.objects.filter(pk=self.conversation_id, user=self.user).first()

    # ── history and summary ─────────────────────────────────────

    def _history(self, conversation):
        if conversation is None or conversation.purpose == Conversation.Purpose.ONBOARDING:
            return None, (), False
        position = None
        if self.message_id:
            position = Message.objects.filter(
                pk=self.message_id, conversation=conversation,
            ).values('created_at', 'id').first()
        messages = Message.objects.filter(conversation=conversation, role__in=HISTORY_ROLES)
        if position is not None:
            messages = messages.before(position['created_at'], position['id'])

        summary_text = None
        coverage = summaries.current(conversation) if summary_enabled() else None
        if coverage is not None and position is not None and (
            (coverage.boundary.created_at, coverage.boundary.pk)
            >= (position['created_at'], position['id'])
        ):
            coverage = None  # it covers the message being answered: not usable for this turn
        if coverage is not None:
            messages = messages.after(coverage.boundary.created_at, coverage.boundary.pk)
            summary_text = truncate(
                guards.strip_markup(coverage.summary.summary_text, limit('summary_max_chars')),
                int(limit('summary_tokens') * 3.5),
            ) or None

        max_messages = limit('max_messages')
        rows = list(messages.order_by('-created_at', '-id')[: max_messages + 1])
        if position is None and rows and rows[0].role == Message.Role.USER and self.message_text:
            # The caller did not say which message is being answered. If it was just
            # persisted it is the newest row: it is sent by the caller, so leave it out here.
            if normalise_text(rows[0].content) == normalise_text(self.message_text):
                rows = rows[1:]

        included: list[dict] = []
        used, cut = 0, False
        for index, row in enumerate(rows):
            if index >= max_messages:
                cut = True
                break
            text = normalise_text(row.content, limit('message_max_chars'), single_line=False)
            if not text:
                continue
            cost = estimate_tokens(text) + PER_MESSAGE_OVERHEAD_TOKENS
            if included and used + cost > limit('history_tokens'):
                cut = True
                break
            included.append({'role': row.role, 'content': text})
            used += cost
        included.reverse()
        return summary_text, tuple(included), cut

    # ── profile, goals, memories ────────────────────────────────

    def _profile_lines(self, topics):
        contract = build_profile_contract(self.user)  # sensitive values are withheld
        if not contract['onboarding']['complete']:
            return ()
        catalog = get_catalog(contract['questionnaire']['version'])
        tiers: dict[int, list[str]] = {}
        for field in catalog.fields:
            if field.id in (ELIGIBILITY_FIELD, GOALS_FIELD) or field.is_sensitive:
                continue
            tier = self._tier(field, topics)
            entry = contract['fields'].get(field.id)
            if tier is None or entry is None or entry['status'] != 'confirmed' or 'value' not in entry:
                continue
            shareable = self._shareable(field, entry['value'])
            if shareable is None:
                continue
            value = normalise_text(format_value(field, shareable), 200)
            if not value:
                continue
            label = field.id.split('.', 1)[1].replace('_', ' ').capitalize()
            stale = ' (may be out of date)' if entry.get('stale') else ''
            tiers.setdefault(tier, []).append(f'- {label}: {value}{stale}')
        lines, used = [], 0
        for tier in sorted(tiers):
            for line in tiers[tier]:
                cost = estimate_tokens(line) + 2
                if used + cost > limit('profile_tokens'):
                    return tuple(lines)
                lines.append(line)
                used += cost
        return tuple(lines)

    @staticmethod
    def _shareable(field, value):
        """The part of a confirmed answer that may go to the model, or ``None`` if none of it may.

        Free text and tags are the user's own words, so they are screened for health detail the
        way a memory is; a few options in questions that are not sensitive are withheld by name
        (``HEALTH_OPTIONS``). Taking something out of a list never turns it into "None": that
        would claim the user said there was nothing."""
        kind = field.type.kind
        withheld = HEALTH_OPTIONS.get(field.id, frozenset())
        if kind == 'text':
            return None if not isinstance(value, str) or guards.is_sensitive_text(value) else value
        if kind in ('tag_list', 'multi_choice'):
            if not isinstance(value, (list, tuple)):
                return None
            if kind == 'tag_list':
                kept = [v for v in value if isinstance(v, str) and not guards.is_sensitive_text(v)]
            else:
                kept = [v for v in value if v not in withheld]
            return kept if kept or not value else None
        if kind == 'choice' and value in withheld:
            return None
        return value

    @staticmethod
    def _tier(field, topics):
        if field.id in CORE_FIELDS or field.section in CORE_SECTIONS:
            return 0
        for rank, topic in enumerate(TOPIC_ORDER, start=1):
            if topic in topics and (
                field.section in TOPIC_SECTIONS[topic] or field.id in TOPIC_EXTRA_FIELDS[topic]
            ):
                return rank
        return None

    def _goal_lines(self):
        goals = Goal.objects.filter(user=self.user, status=Goal.Status.ACTIVE).order_by(
            '-updated_at', '-id'
        )[: limit('goals_max')]
        lines = []
        for goal in goals:
            title = normalise_text(goal.title, 120)
            if not title:
                continue
            detail = [goal.get_category_display(), f'{goal.progress_pct}% done']
            if goal.target_date:
                detail.append(f'target {goal.target_date.isoformat()}')
            lines.append(f"- {title} ({', '.join(detail)})")
        return tuple(lines)

    def _memory_lines(self):
        if not memory_enabled():
            return ()
        query = self.message_text
        items = memory_services.select_for_context(
            self.user, query, max_items=limit('memory_max'),
            token_budget=limit('memory_tokens'), now=self.now,
        )
        return tuple(f'- {item.text} (said {item.observed_on.isoformat()})' for item in items)

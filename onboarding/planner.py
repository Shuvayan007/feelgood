"""The questionnaire state machine that drives the onboarding chat.

Everything here is decided from the catalog and the user's stored answers and drafts. No
language-model output is consulted: the model may phrase a reply, but it cannot choose the
next question, skip one, or mark anything complete.

A question is *addressed* once it has a resolved answer (confirmed, skipped or declined)
or a pending suggestion; the chat moves on from addressed questions, and the user reviews
and confirms all suggestions before onboarding can complete.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .catalog.schema import ELIGIBILITY_FIELD, Field
from .catalog.types import DAYS
from .display import DAY_LABELS, format_value
from .services import ADULT, CONFIRMED, DECLINED, SKIPPED, UNDERAGE, ProfileService

DRAFT = 'draft'
ADDRESSED = frozenset({CONFIRMED, SKIPPED, DECLINED, DRAFT})


@dataclass(frozen=True)
class Step:
    """What the conversation should do next."""

    kind: str  # eligibility | question | review | complete | ineligible
    field: Field | None = None


class Planner:
    def __init__(self, service: ProfileService):
        self.service = service
        self.catalog = service.catalog
        self.snap = service.snapshot()
        self._candidates: list[dict[str, Any]] | None = None

    # ── what is asked ───────────────────────────────────────────

    def goal_candidates(self) -> list[dict[str, Any]]:
        if self._candidates is None:
            self._candidates = self.service.existing_goal_candidates()
        return self._candidates

    def askable(self) -> list[Field]:
        """Questions the chat asks, in catalog order. Eligibility is handled separately.
        Linking existing goals is volunteered, so it is only offered when there are goals."""
        asked = []
        for field in self.catalog.fields:
            if field.id == ELIGIBILITY_FIELD:
                continue
            if field.blocks_completion or (field.type.kind == 'goal_refs' and self.goal_candidates()):
                asked.append(field)
        return asked

    def is_askable(self, field_id: str) -> bool:
        return any(f.id == field_id for f in self.askable())

    def status(self, field: Field) -> str:
        """A pending suggestion is the user's latest word on a question, so it wins over a
        stored answer (which it will replace if they confirm it at review)."""
        if field.id in self.snap.drafts:
            return DRAFT
        # unknown, or needs_review after a questionnaire upgrade, otherwise the stored status
        return self.service.resolution(field, self.snap.answers.get(field.id))

    def addressed(self, field: Field) -> bool:
        return self.status(field) in ADDRESSED

    def current_value(self, field: Field) -> Any:
        """The value the user currently has for a question (suggestion or confirmed)."""
        status = self.status(field)
        if status == DRAFT:
            return self.snap.drafts[field.id].value
        if status == CONFIRMED:
            return self.snap.answers[field.id].value
        return None

    def current_display(self, field: Field) -> str | None:
        value = self.current_value(field)
        if value is None:
            return None
        return format_value(field, value, goal_titles=self.goal_titles())

    def goal_titles(self) -> dict[int, str]:
        return {c['id']: c['title'] for c in self.goal_candidates()}

    # ── sequencing ──────────────────────────────────────────────

    def next_unaddressed(self) -> Field | None:
        return next((f for f in self.askable() if not self.addressed(f)), None)

    def previous_addressed(self, field_id: str | None) -> Field | None:
        """The question before ``field_id`` (or the last one when ``None``) that has an answer."""
        fields = self.askable()
        ids = [f.id for f in fields]
        end = ids.index(field_id) if field_id in ids else len(fields)
        return next((f for f in reversed(fields[:end]) if self.addressed(f)), None)

    def focus(self) -> Field | None:
        """The question the conversation is on: the stored position if it is a valid
        question (the user may be revisiting an answered one), else the next unanswered."""
        session = self.snap.session
        pointer = session.current_field_id if session else ''
        if pointer and self.is_askable(pointer):
            return self.catalog.field(pointer)
        return self.next_unaddressed()

    def step(self) -> Step:
        if self.snap.eligibility == UNDERAGE:
            return Step('ineligible')
        if self.snap.eligibility != ADULT:
            return Step('eligibility', self.catalog.eligibility_field)
        if self.snap.onboarded:
            return Step('complete')
        field = self.focus()
        return Step('question', field) if field is not None else Step('review')

    # ── sections ────────────────────────────────────────────────

    def section_position(self, field: Field) -> tuple[int, int]:
        ids = [s.id for s in self.catalog.sections]
        return ids.index(field.section) + 1, len(ids)

    def section_has_sensitive(self, section_id: str) -> bool:
        return any(f.is_sensitive for f in self.catalog.fields_in(section_id))

    def unaddressed_skippable(self, section_id: str, *, excluding: str | None = None) -> list[Field]:
        return [
            f for f in self.askable()
            if f.section == section_id and f.can_skip and f.id != excluding
            and not self.addressed(f)
        ]

    # ── the interface the client renders ────────────────────────

    def progress(self) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Overall and per-section progress, counting suggestions as addressed."""

        def done(field: Field) -> bool:
            if field.id == ELIGIBILITY_FIELD:
                return self.snap.eligibility == ADULT
            return self.addressed(field)

        blocking = [f for f in self.catalog.fields if f.blocks_completion]
        sections = []
        for index, section in enumerate(self.catalog.sections, start=1):
            fields = [f for f in blocking if f.section == section.id]
            finished = sum(1 for f in fields if done(f))
            status = (
                'done' if finished == len(fields)
                else 'in_progress' if finished else 'not_started'
            )
            sections.append({
                'id': section.id, 'title': section.title, 'order': index, 'status': status,
                'addressed': finished, 'total': len(fields),
            })
        addressed = sum(1 for f in blocking if done(f))
        total = len(blocking)
        overall = {
            'addressed': addressed, 'total': total,
            'percent': int(100 * addressed / total) if total else 100,
        }
        return overall, sections

    def control(self, field: Field) -> dict[str, Any]:
        """How the client should offer an answer. ``type`` is the catalog value type."""
        return {**self._control(field), 'type': field.type.kind}

    def _control(self, field: Field) -> dict[str, Any]:
        t = field.type
        kind = t.kind
        if kind == 'choice':
            return {'kind': 'buttons', 'options': t.describe()['choices']}
        if kind == 'multi_choice':
            return {
                'kind': 'checkboxes', 'options': t.describe()['choices'], 'ordered': t.ordered,
                'min': t.min_items, 'max': t.max_items, 'allow_none': t.supports_none,
            }
        if kind == 'tag_list':
            return {
                'kind': 'text', 'allow_none': True,
                'placeholder': f'Separate items with commas (up to {t.max_items})',
            }
        if kind == 'injury_list':
            return {
                'kind': 'text', 'allow_none': True,
                'placeholder': 'e.g. left knee, recovering',
            }
        if kind == 'weekly_availability':
            return {
                'kind': 'week_grid', 'max': t.max_minutes_per_day,
                'days': [{'value': d, 'label': DAY_LABELS[d]} for d in DAYS],
            }
        if kind == 'time_of_day':
            return {'kind': 'time'}
        if kind == 'timezone':
            return {'kind': 'timezone', 'placeholder': 'e.g. Asia/Kolkata'}
        if kind in ('number', 'integer'):
            spec = t.spec()
            return {
                'kind': 'number', 'min': spec['minimum'], 'max': spec['maximum'],
                'unit': t.unit, 'units': spec.get('accepted_units') or [t.unit],
                'step': 0.1 if kind == 'number' else 1,
            }
        if kind == 'goal_refs':
            return {
                'kind': 'goals', 'allow_none': True,
                'options': [{'value': c['id'], 'label': c['title']} for c in self.goal_candidates()],
                'max': t.max_items,
            }
        return {'kind': 'text', 'placeholder': 'Type your answer'}

    def actions(self, step: Step) -> list[dict[str, str]]:
        """Controls other than answering: skip / decline / back / skip the rest of a section.

        Each one names the question (or section) it is for. The client sends that back with
        the action, so a window that is out of date cannot act on a question it never showed.
        """
        if step.kind != 'question':
            return [{'id': 'back', 'label': 'Back'}] if step.kind == 'review' else []
        field = step.field
        here = {'field_id': field.id}
        actions = []
        if self.addressed(field):
            actions.append({'id': 'next', 'label': 'Keep this and continue', **here})
        if field.can_skip:
            actions += [
                {'id': 'skip', 'label': 'Skip', **here},
                {'id': 'decline', 'label': 'Prefer not to say', **here},
            ]
        if self.previous_addressed(field.id) is not None:
            actions.append({'id': 'back', 'label': 'Back', **here})
        if self.unaddressed_skippable(field.section, excluding=field.id):
            section = {'section_id': field.section}
            actions += [
                {'id': 'skip_section', 'label': 'Skip the rest of this section', **section},
                {'id': 'decline_section', 'label': 'Prefer not to say for the rest', **section},
            ]
        return actions

    def describe(self, step: Step) -> dict[str, Any]:
        """The state of the conversation as the client needs to draw it."""
        overall, sections = self.progress()
        ui: dict[str, Any] = {
            'kind': step.kind,
            'progress': overall,
            'eligibility': ProfileService._eligibility_payload(self.snap.eligibility),
            'sections': sections,
            'actions': self.actions(step),
            'pending_suggestions': len(self.snap.drafts),
        }
        if step.kind == 'eligibility':
            ui['question'] = step.field.question
            ui['why'] = step.field.why
            ui['control'] = {
                'kind': 'confirm_adult',
                'options': [
                    {'value': True, 'label': "Yes, I'm 18 or older"},
                    {'value': False, 'label': "No, I'm under 18"},
                ],
            }
        elif step.kind == 'question':
            field = step.field
            index, total = self.section_position(field)
            ui.update({
                'field_id': field.id,
                'question': field.question,
                'why': field.why,
                'requirement': field.requirement.value,
                'sensitive': field.is_sensitive,
                'section': {
                    'id': field.section, 'title': self.catalog.section(field.section).title,
                    'index': index, 'total': total,
                },
                'status': self.status(field),
                'current': self.current_display(field),
                'control': self.control(field),
            })
        return ui

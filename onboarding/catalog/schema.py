"""Questionnaire schema: sections, fields and the versioned catalog that holds them.

A catalog version is an immutable release. Data-affecting definitions (ids,
types, bounds, requirement, sensitivity, units...) never change once a version
ships; a change means a new version. Question wording is not part of the
fingerprint so copy edits stay cheap. See docs/profile-contract.md.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping

from ..errors import UnknownField, UnknownSection
from .types import ValueType

ELIGIBILITY_FIELD = 'eligibility.adult_confirmed'

# Legacy ``core.UserProfile`` columns that mirror a questionnaire answer.
PROJECTION_ATTRS = (
    'display_name', 'age_range', 'timezone', 'schedule_type', 'available_hours_per_week',
)

_FIELD_ID_RE = re.compile(r'^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$')
_SECTION_ID_RE = re.compile(r'^[a-z][a-z0-9_]*$')


class Requirement(str, Enum):
    # Must be confirmed with a valid value; cannot be skipped or declined.
    REQUIRED = 'required'
    # Asked, but the user may answer, skip or decline. Must be resolved before completion.
    OPTIONAL = 'optional'
    # Only captured if the user brings it up; never blocks completion and is not asked.
    VOLUNTEERED = 'volunteered'


class Sensitivity(str, Enum):
    STANDARD = 'standard'
    # Health- or wellbeing-related. Optional, redacted from the read contract by default.
    SENSITIVE = 'sensitive'


@dataclass(frozen=True)
class Section:
    id: str
    title: str
    summary: str


@dataclass(frozen=True)
class Field:
    id: str
    section: str
    type: ValueType
    question: str
    requirement: Requirement
    sensitivity: Sensitivity = Sensitivity.STANDARD
    why: str = ''
    # Confirmed answers older than this are reported as stale (None = never goes stale).
    refresh_after_days: int | None = None
    # First catalog version in which this definition is valid. Answers recorded under
    # an earlier version are kept for review but must be re-confirmed.
    compatible_since: int = 1
    safety_topic: str | None = None
    # Legacy UserProfile column kept in sync by the service (never written directly).
    projection: str | None = None
    # Cross-field rules, declared on both sides.
    disjoint_with: tuple[str, ...] = ()
    differs_from: tuple[str, ...] = ()

    @property
    def is_sensitive(self) -> bool:
        return self.sensitivity is Sensitivity.SENSITIVE

    @property
    def is_required(self) -> bool:
        return self.requirement is Requirement.REQUIRED

    @property
    def blocks_completion(self) -> bool:
        return self.requirement is not Requirement.VOLUNTEERED

    @property
    def can_skip(self) -> bool:
        return not self.is_required

    can_decline = can_skip
    can_clear = can_skip

    @property
    def unit(self) -> str | None:
        return self.type.unit

    def spec(self) -> dict[str, Any]:
        return {
            'id': self.id,
            'section': self.section,
            'type': self.type.spec(),
            'requirement': self.requirement.value,
            'sensitivity': self.sensitivity.value,
            'refresh_after_days': self.refresh_after_days,
            'compatible_since': self.compatible_since,
            'safety_topic': self.safety_topic,
            'projection': self.projection,
            'disjoint_with': sorted(self.disjoint_with),
            'differs_from': sorted(self.differs_from),
        }

    def describe(self) -> dict[str, Any]:
        return {
            'id': self.id,
            'question': self.question,
            'why': self.why,
            'requirement': self.requirement.value,
            'sensitivity': self.sensitivity.value,
            'unit': self.unit,
            'can_skip': self.can_skip,
            'can_decline': self.can_decline,
            'can_clear': self.can_clear,
            'refresh_after_days': self.refresh_after_days,
            'compatible_since': self.compatible_since,
            'safety_topic': self.safety_topic,
            'type': self.type.describe(),
        }


@dataclass(frozen=True)
class Catalog:
    version: int
    sections: tuple[Section, ...]
    fields: tuple[Field, ...]
    safety_topics: Mapping[str, str]

    def __post_init__(self):
        object.__setattr__(self, '_fields_by_id', {f.id: f for f in self.fields})
        object.__setattr__(self, '_sections_by_id', {s.id: s for s in self.sections})
        object.__setattr__(self, '_positions', {f.id: i for i, f in enumerate(self.fields)})
        self._validate()

    # ── lookup ──────────────────────────────────────────────────

    def get(self, field_id: str) -> Field | None:
        return self._fields_by_id.get(field_id)

    def field(self, field_id: str) -> Field:
        found = self._fields_by_id.get(field_id)
        if found is None:
            raise UnknownField('This question does not exist.', field_id=field_id)
        return found

    def section(self, section_id: str) -> Section:
        found = self._sections_by_id.get(section_id)
        if found is None:
            raise UnknownSection('This section does not exist.')
        return found

    def fields_in(self, section_id: str) -> tuple[Field, ...]:
        return tuple(f for f in self.fields if f.section == section_id)

    def position(self, field_id: str) -> int:
        return self._positions[field_id]

    def topic_fields(self, topic: str) -> tuple[Field, ...]:
        return tuple(f for f in self.fields if f.safety_topic == topic)

    @property
    def eligibility_field(self) -> Field:
        return self._fields_by_id[ELIGIBILITY_FIELD]

    @property
    def required_fields(self) -> tuple[Field, ...]:
        return tuple(f for f in self.fields if f.is_required)

    # ── description ─────────────────────────────────────────────

    def fingerprint(self) -> str:
        payload = {
            'version': self.version,
            'sections': [s.id for s in self.sections],
            'fields': [f.spec() for f in self.fields],
            'safety_topics': sorted(self.safety_topics),
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(',', ':'))
        return hashlib.sha256(canonical.encode()).hexdigest()

    def describe(self) -> dict[str, Any]:
        return {
            'version': self.version,
            'fingerprint': self.fingerprint(),
            'sections': [
                {
                    'id': s.id, 'title': s.title, 'summary': s.summary, 'order': i + 1,
                    'fields': [f.describe() for f in self.fields_in(s.id)],
                }
                for i, s in enumerate(self.sections)
            ],
            'safety_topics': dict(self.safety_topics),
        }

    # ── self-check (fails at import time, so a bad catalog never ships) ─

    def _validate(self) -> None:
        def fail(message: str):
            raise ValueError(f'Catalog v{self.version}: {message}')

        if len(self._sections_by_id) != len(self.sections):
            fail('duplicate section ids')
        if len(self._fields_by_id) != len(self.fields):
            fail('duplicate field ids')
        for section in self.sections:
            if not _SECTION_ID_RE.match(section.id):
                fail(f'bad section id {section.id!r}')
        section_order = {s.id: i for i, s in enumerate(self.sections)}
        last_section = -1
        for f in self.fields:
            if not _FIELD_ID_RE.match(f.id):
                fail(f'bad field id {f.id!r}')
            if f.section not in section_order:
                fail(f'{f.id}: unknown section {f.section!r}')
            if section_order[f.section] < last_section:
                fail(f'{f.id}: fields must be listed in section order')
            last_section = section_order[f.section]
            if f.is_required and f.is_sensitive:
                fail(f'{f.id}: sensitive questions must stay optional')
            if f.compatible_since > self.version:
                fail(f'{f.id}: compatible_since is newer than the catalog')
            if f.safety_topic is not None and f.safety_topic not in self.safety_topics:
                fail(f'{f.id}: unknown safety topic {f.safety_topic!r}')
            if f.projection is not None and f.projection not in PROJECTION_ATTRS:
                fail(f'{f.id}: unknown projection {f.projection!r}')
            for other_id in (*f.disjoint_with, *f.differs_from):
                other = self._fields_by_id.get(other_id)
                if other is None:
                    fail(f'{f.id}: relation to unknown field {other_id!r}')
                if f.id not in (*other.disjoint_with, *other.differs_from):
                    fail(f'{f.id} <-> {other_id}: relations must be declared on both fields')
        for section in self.sections:
            if not any(f.blocks_completion for f in self.fields_in(section.id)):
                fail(f'section {section.id!r} needs at least one required or optional question')
        projections = [f.projection for f in self.fields if f.projection]
        if len(projections) != len(set(projections)):
            fail('a legacy column can only mirror one question')
        eligibility = self._fields_by_id.get(ELIGIBILITY_FIELD)
        if eligibility is None or not eligibility.is_required:
            fail(f'{ELIGIBILITY_FIELD} must exist and be required')

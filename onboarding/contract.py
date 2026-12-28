"""The versioned profile read contract for future applications.

``build_profile_contract`` is the only producer of this shape. It is read-only,
user-scoped (it takes the authenticated user, never an id) and documented in
docs/profile-contract.md. Bump ``CONTRACT_VERSION`` only for breaking changes to this
response shape; adding questions to the catalog is additive.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone
from typing import Any

from django.utils import timezone

from .catalog.schema import ELIGIBILITY_FIELD, Requirement
from .lookups import linkable_goals
from .messages import CONTRACT_DISCLAIMER
from .services import (
    ADULT, CONFIRMED, DECLINED, NEEDS_REVIEW, SKIPPED, UNKNOWN, ProfileService, snapshot_status,
)

CONTRACT_NAME = 'feelgood.profile'
CONTRACT_VERSION = 1

GOALS_FIELD = 'goals.linked_goal_ids'


def _iso(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    return moment.astimezone(dt_timezone.utc).isoformat().replace('+00:00', 'Z')


def build_profile_contract(user, *, include_sensitive: bool = False, now: datetime | None = None) -> dict[str, Any]:
    now = now or timezone.now()
    service = ProfileService(user)
    snap = service.snapshot()
    catalog = snap.catalog
    adult = snap.eligibility == ADULT

    statuses: dict[str, str] = {}
    fields: dict[str, dict[str, Any]] = {}
    stale: list[str] = []
    for field in catalog.fields:
        answer = snap.answers.get(field.id)
        # Until adulthood is confirmed nothing else is exposed, whatever the rows say.
        visible = adult or field.id == ELIGIBILITY_FIELD
        status = service.resolution(field, answer) if visible else UNKNOWN
        statuses[field.id] = status
        entry: dict[str, Any] = {
            'section': field.section,
            'status': status,
            'requirement': field.requirement.value,
            'sensitivity': field.sensitivity.value,
            'unit': field.unit,
            'source': answer.source if visible and answer is not None else None,
            'question_version': answer.question_version if visible and answer is not None else None,
            'updated_at': _iso(answer.updated_at) if visible and answer is not None else None,
            'confirmed_at': _iso(answer.confirmed_at) if status == CONFIRMED else None,
            'refresh_due_at': None,
            'stale': False,
        }
        if status == CONFIRMED:
            if field.refresh_after_days is not None:
                due = answer.confirmed_at + timedelta(days=field.refresh_after_days)
                entry['refresh_due_at'] = _iso(due)
                entry['stale'] = now > due
                if entry['stale']:
                    stale.append(field.id)
            if field.is_sensitive and not include_sensitive:
                entry['redacted'] = True
            else:
                entry['value'] = answer.value
                entry['none'] = field.type.is_none(answer.value)
        fields[field.id] = entry

    blocking = [f for f in catalog.fields if f.blocks_completion]
    optional = [f for f in catalog.fields if f.requirement is Requirement.OPTIONAL]
    resolved = sum(
        1 for f in blocking
        if (statuses[f.id] == CONFIRMED if f.is_required else statuses[f.id] in (CONFIRMED, SKIPPED, DECLINED))
    )
    completeness = {
        'percent_resolved': int(100 * resolved / len(blocking)) if blocking else 100,
        'missing_required': [f.id for f in catalog.required_fields if statuses[f.id] != CONFIRMED],
        'unresolved_optional': [
            f.id for f in optional if statuses[f.id] not in (CONFIRMED, SKIPPED, DECLINED)
        ],
        'skipped': [f.id for f in catalog.fields if statuses[f.id] == SKIPPED],
        'declined': [f.id for f in catalog.fields if statuses[f.id] == DECLINED],
        'needs_review': [f.id for f in catalog.fields if statuses[f.id] == NEEDS_REVIEW],
        'stale': stale,
        'pending_drafts': len(snap.drafts) if adult else 0,
    }

    return {
        'contract': {'name': CONTRACT_NAME, 'version': CONTRACT_VERSION},
        'generated_at': _iso(now),
        'include_sensitive': include_sensitive,
        'questionnaire': {'version': catalog.version, 'fingerprint': catalog.fingerprint()},
        'onboarding': {
            'complete': snap.onboarded,
            'status': snapshot_status(snap),
            'completed_at': _iso(snap.session.completed_at) if snap.onboarded else None,
        },
        'eligibility': {
            'status': snap.eligibility,
            'confirmed_at': _iso(snap.answers[ELIGIBILITY_FIELD].confirmed_at)
            if ELIGIBILITY_FIELD in snap.answers and statuses[ELIGIBILITY_FIELD] == CONFIRMED else None,
        },
        'sections': [
            {'id': s.id, 'title': s.title, 'field_ids': [f.id for f in catalog.fields_in(s.id)]}
            for s in catalog.sections
        ],
        'fields': fields,
        'goals': _linked_goals(user, fields.get(GOALS_FIELD), snap.answers.get(GOALS_FIELD)),
        'completeness': completeness,
        'safety': _safety(catalog, statuses, snap),
        'disclaimer': CONTRACT_DISCLAIMER,
    }


def _linked_goals(user, entry, answer) -> dict[str, Any]:
    """Goals are owned by the goals app. The profile only points at them; details are live."""
    linked: list[dict[str, Any]] = []
    if entry is not None and entry['status'] == CONFIRMED and answer is not None:
        ids = list(answer.value)
        found = {g.pk: g for g in linkable_goals(user.pk).filter(id__in=ids)}
        linked = [
            {
                'id': found[goal_id].pk,
                'title': found[goal_id].title,
                'category': found[goal_id].category,
                'status': found[goal_id].status,
                'target_date': found[goal_id].target_date.isoformat() if found[goal_id].target_date else None,
                'progress_pct': found[goal_id].progress_pct,
            }
            for goal_id in ids if goal_id in found
        ]
    return {'owner': 'goals.Goal', 'linked': linked}


def _safety(catalog, statuses, snap) -> dict[str, Any]:
    """Summarise reported-versus-missing safety inputs. This is never a clearance."""
    topics: dict[str, Any] = {}
    unresolved: list[str] = []
    for topic, description in catalog.safety_topics.items():
        topic_fields = catalog.topic_fields(topic)
        asked = [f for f in topic_fields if f.blocks_completion]
        confirmed = [f for f in topic_fields if statuses[f.id] == CONFIRMED]
        reported = any(
            not f.type.is_none(snap.answers[f.id].value) for f in confirmed
        )
        if reported:
            state = 'reported'
        elif asked and all(statuses[f.id] == CONFIRMED for f in asked):
            state = 'none_reported'
        elif not asked and confirmed:
            state = 'none_reported'
        else:
            state = 'not_provided'
        topics[topic] = {
            'description': description,
            'status': state,
            'fields': {f.id: statuses[f.id] for f in topic_fields},
            # Something was reported but other questions in the topic are still open.
            'incomplete': state == 'reported' and any(statuses[f.id] != CONFIRMED for f in asked),
        }
        if asked and state == 'not_provided':
            unresolved.append(topic)

    reasons = []
    if snap.eligibility != ADULT:
        reasons.append('eligibility_not_confirmed')
    elif not snap.onboarded:
        reasons.append('onboarding_incomplete')
    reasons.extend(f'{topic}_not_provided' for topic in unresolved)
    return {
        'clearance': 'not_assessed',
        'topics': topics,
        'unresolved_topics': unresolved,
        'limit_recommendations': bool(reasons),
        'limit_reasons': reasons,
    }

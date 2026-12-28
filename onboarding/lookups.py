"""Database-backed collaborators for catalog validation, kept out of the pure catalog."""
from __future__ import annotations

from typing import Sequence

from .catalog.types import CleanContext

# Goals a wellness profile may point at. The profile never copies a goal: ``Goal`` stays
# the single owner and the contract resolves these ids live.
LINKABLE_CATEGORIES = ('fitness', 'lifestyle')
LINKABLE_STATUSES = ('draft', 'active', 'paused')


def linkable_goals(user_id):
    from goals.models import Goal

    return Goal.objects.filter(
        user_id=user_id, category__in=LINKABLE_CATEGORIES, status__in=LINKABLE_STATUSES,
    )


def clean_context(user_id) -> CleanContext:
    def valid_goal_ids(ids: Sequence[int]) -> set[int]:
        return set(linkable_goals(user_id).filter(id__in=ids).values_list('id', flat=True))

    return CleanContext(valid_goal_ids=valid_goal_ids)

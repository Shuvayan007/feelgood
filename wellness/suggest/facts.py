"""What is known about a person, read the way docs/profile-contract.md asks a consumer to.

Three of the contract's rules are built in, so the rest of the package cannot get them wrong:

* anything that is not *confirmed* is unknown, never "no";
* only a confirmed "none" means none: ``items`` is empty for both, ``knows`` tells them apart;
* an answer that has gone out of date still counts for what it *reports*, but it can no longer
  vouch for there being nothing to report, so ``knows`` is false for it.
"""
from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone

from onboarding.catalog import get_catalog
from onboarding.contract import build_profile_contract
from onboarding.display import format_value


class Facts:
    def __init__(self, contract: dict[str, Any]):
        self._fields = contract['fields']
        self._catalog = get_catalog(contract['questionnaire']['version'])
        # Complete also means a confirmed adult: the service checks that every time.
        self.ready: bool = contract['onboarding']['complete']

    @classmethod
    def of(cls, user, now=None) -> 'Facts':
        # The sensitive answers are the ones that keep suggestions safe, so this asks for them.
        return cls(build_profile_contract(user, include_sensitive=True, now=now))

    def value(self, field_id: str, default: Any = None) -> Any:
        """The confirmed value, or ``default`` when there is none."""
        entry = self._fields.get(field_id, {})
        return entry['value'] if entry.get('status') == 'confirmed' and 'value' in entry else default

    def items(self, field_id: str) -> list:
        """What was listed. Empty for "none" and for "we don't know": see ``knows``."""
        return self.value(field_id) or []

    def knows(self, field_id: str) -> bool:
        """Answered, and recently enough to base a decision about safety on."""
        entry = self._fields.get(field_id, {})
        return entry.get('status') == 'confirmed' and not entry.get('stale')

    def shown(self, field_id: str) -> str:
        """The confirmed value as the person would say it, or an empty string."""
        value = self.value(field_id)
        return '' if value is None else format_value(self._catalog.field(field_id), value)

    def today(self) -> int:
        """Today's weekday where the person is (Monday is 0)."""
        return timezone.localdate(timezone=self.zone()).weekday()

    def zone(self) -> ZoneInfo:
        """Their timezone, or UTC."""
        try:
            return ZoneInfo(self.value('communication.timezone', 'UTC'))
        except (ZoneInfoNotFoundError, ValueError):
            return ZoneInfo('UTC')

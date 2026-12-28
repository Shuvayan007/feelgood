"""Registry of released questionnaire versions.

Older versions stay importable so answers recorded under them can be interpreted
and carried forward. Read ``CURRENT_VERSION`` through ``get_catalog()`` (not by
importing the name) so a version bump takes effect everywhere at once.
"""
from __future__ import annotations

from .schema import ELIGIBILITY_FIELD, Catalog, Field, Requirement, Section, Sensitivity
from .v1 import CATALOG as CATALOG_V1

CATALOGS: dict[int, Catalog] = {1: CATALOG_V1}
CURRENT_VERSION = 1


def get_catalog(version: int | None = None) -> Catalog:
    version = CURRENT_VERSION if version is None else version
    try:
        return CATALOGS[version]
    except KeyError:
        raise KeyError(f'Unknown questionnaire version {version}') from None


__all__ = [
    'CATALOGS', 'CURRENT_VERSION', 'ELIGIBILITY_FIELD', 'Catalog', 'Field', 'Requirement',
    'Section', 'Sensitivity', 'get_catalog',
]

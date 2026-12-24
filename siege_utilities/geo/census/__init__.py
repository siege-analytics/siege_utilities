"""
Census API subpackage — split components of CensusAPIClient.

Each module handles one concern:

- **variable_registry** — variable groups, descriptions, lookup, metadata
- **dataset_selector** — pure-logic dataset/geography validation and URL building
- **api** — HTTP transport, caching, rate limiting, response processing
- **catalog** — hierarchical table metadata (Dataset → Subject → Family → Table → Variable)
- **catalog_populator** — fetches metadata from Census API to populate the catalog

Submodules load on first attribute access via PEP 562 ``__getattr__`` (#2295).
The eager imports this previously used pulled pandas (via ``variable_registry``
/ ``api`` / ``catalog_populator``) just to reach the pure-Python catalog
metadata types (``CensusCatalogDataset``, ``FamilyType``, …), so those contract
types could not be imported on a minimal install. Lazy loading keeps every
public name resolvable (``from siege_utilities.geo.census import X`` still works)
while deferring the heavy modules until something that needs them is accessed.
"""

import importlib
import sys

_LAZY_IMPORTS = {
    # pure-Python catalog metadata types (importable without pandas)
    "CensusCatalog": ".catalog",
    "CensusCatalogDataset": ".catalog",
    "CensusFamily": ".catalog",
    "CensusSubject": ".catalog",
    "CensusTable": ".catalog",
    "CensusVariable": ".catalog",
    "FamilyType": ".catalog",
    "SearchLevel": ".catalog",
    "SearchResult": ".catalog",
    # heavy components (pandas / HTTP), loaded on first access
    "VariableRegistry": ".variable_registry",
    "DatasetSelector": ".dataset_selector",
    "CensusAPI": ".api",
    "CensusCatalogPopulator": ".catalog_populator",
    "CatalogCache": ".catalog_cache",
    "CatalogLoader": ".catalog_cache",
}

# ``tiger_state`` is exposed as the submodule object itself, not an attribute of
# a module, so it is resolved separately from the attribute registry above.
_LAZY_SUBMODULES = {"tiger_state": ".tiger_state"}

__all__ = [
    "CatalogCache",
    "CatalogLoader",
    "CensusAPI",
    "CensusCatalog",
    "CensusCatalogDataset",
    "CensusCatalogPopulator",
    "CensusFamily",
    "CensusSubject",
    "CensusTable",
    "CensusVariable",
    "DatasetSelector",
    "FamilyType",
    "SearchLevel",
    "SearchResult",
    "VariableRegistry",
    "tiger_state",
]


def __getattr__(name):
    submodule_path = _LAZY_SUBMODULES.get(name)
    if submodule_path is not None:
        value = importlib.import_module(submodule_path, __name__)
        setattr(sys.modules[__name__], name, value)
        return value
    module_path = _LAZY_IMPORTS.get(name)
    if module_path is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod = importlib.import_module(module_path, __name__)
    value = getattr(mod, name)
    setattr(sys.modules[__name__], name, value)
    return value


def __dir__():
    return sorted(set(list(globals().keys()) + list(_LAZY_IMPORTS.keys()) + list(_LAZY_SUBMODULES.keys())))

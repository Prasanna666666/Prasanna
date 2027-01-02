"""Vulture whitelist: names the XML library (expat) calls, which this code does not call directly."""

# ruff: noqa: F821 - `_` is never run; vulture reads these attribute accesses as uses.

_.defused_start_doctype_decl  # noqa: B018 - vulture whitelist, read as a use
_.has_internal_subset  # noqa: B018 - vulture whitelist, read as a use

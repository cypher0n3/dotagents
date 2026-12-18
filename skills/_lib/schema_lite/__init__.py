"""Validate data against the JSON Schema subset in docs/specs/yaml-lite.md, standard library only."""

from __future__ import annotations

from .validator import SchemaError, SchemaValidationError, iter_errors, resolve, validate

__all__ = ["SchemaError", "SchemaValidationError", "iter_errors", "resolve", "validate"]

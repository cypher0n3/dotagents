"""A hand-written validator for the JSON Schema keywords our schemas use.

docs/specs/yaml-lite.md, Schema Subset, lists the keywords and their rules.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator

# Keywords that describe a schema without constraining the data.
_ANNOTATIONS = frozenset({"$schema", "$id", "$comment", "$defs", "title", "description",
                          "default", "examples", "format"})


class SchemaError(ValueError):
    """The schema itself is malformed or uses a keyword this validator does not support."""


class SchemaValidationError(ValueError):
    """The data does not match the schema; path is the JSON path of the failing value."""

    def __init__(self, path: str, message: str) -> None:
        self.path = path
        self.message = message
        super().__init__(f"{path}: {message}")


def validate(instance: object, schema: dict) -> None:
    """Raise SchemaValidationError for the first place instance does not match schema."""
    for error in iter_errors(instance, schema):
        raise error


def iter_errors(instance: object, schema: dict) -> list[SchemaValidationError]:
    """Return every place instance does not match schema, in document order."""
    return list(_Validator(schema).check(instance, schema, "$"))


def resolve(schema: object, root: dict) -> object:
    """Follow local $ref pointers from schema until it names no other schema; raise SchemaError for a $ref that
    is not local or does not resolve."""
    while isinstance(schema, dict) and "$ref" in schema:
        schema = _target(schema["$ref"], root)
    return schema


def _target(ref: object, root: dict) -> object:
    """Return the schema one local $ref points at in root."""
    if not isinstance(ref, str) or not ref.startswith("#"):
        raise SchemaError(f"only local $ref values such as '#/$defs/name' are supported, got {ref!r}")
    target: object = root
    for part in filter(None, ref[1:].split("/")):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(target, dict) or part not in target:
            raise SchemaError(f"$ref {ref!r} does not resolve")
        target = target[part]
    return target


def _type_matches(name: str, value: object) -> bool:
    """Return whether value is of the JSON Schema type name; a bool is never a number."""
    is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
    checks: dict[str, Callable[[], bool]] = {
        "object": lambda: isinstance(value, dict),
        "array": lambda: isinstance(value, list),
        "string": lambda: isinstance(value, str),
        "integer": lambda: is_number and float(value).is_integer(),  # type: ignore[arg-type]
        "number": lambda: is_number,
        "boolean": lambda: isinstance(value, bool),
        "null": lambda: value is None,
    }
    if name not in checks:
        raise SchemaError(f"unknown type {name!r}")
    return checks[name]()


def _canonical(value: object) -> str:
    """Return a key under which two values are equal exactly when JSON Schema calls them equal."""
    def tag(item: object) -> object:
        if isinstance(item, bool) or item is None:
            return ["literal", item]
        if isinstance(item, (int, float)):
            return ["number", float(item)]
        if isinstance(item, dict):
            return ["object", {key: tag(child) for key, child in item.items()}]
        if isinstance(item, list):
            return ["array", [tag(child) for child in item]]
        return ["string", item]
    return json.dumps(tag(value), sort_keys=True)


def _describe(value: object) -> str:
    """Return value as JSON for an error message."""
    return json.dumps(value, default=str)


class _Validator:
    """Check values against one root schema; each keyword method yields the errors it finds."""

    def __init__(self, root: dict) -> None:
        self.root = root
        self.keywords: dict[str, Callable[[object, object, dict, str], Iterator[SchemaValidationError]]] = {
            "$ref": self._ref, "type": self._type, "enum": self._enum, "const": self._const,
            "properties": self._properties, "required": self._required,
            "additionalProperties": self._additional, "items": self._items, "uniqueItems": self._unique,
            "minLength": self._min_length, "maxLength": self._max_length, "pattern": self._pattern,
            "minimum": self._minimum, "maximum": self._maximum, "oneOf": self._one_of,
        }

    def check(self, value: object, schema: object, path: str) -> Iterator[SchemaValidationError]:
        """Yield every error of value against schema; raise SchemaError for a keyword this validator lacks."""
        if schema is True:
            return
        if schema is False:
            yield SchemaValidationError(path, "no value is allowed here")
            return
        if not isinstance(schema, dict):
            raise SchemaError(f"a schema must be an object or a boolean, got {_describe(schema)}")
        for keyword, argument in schema.items():
            if keyword in _ANNOTATIONS:
                continue
            if keyword not in self.keywords:
                raise SchemaError(f"unsupported schema keyword {keyword!r}")
            yield from self.keywords[keyword](value, argument, schema, path)

    def _ref(self, value: object, ref: object, _schema: dict, path: str) -> Iterator[SchemaValidationError]:
        yield from self.check(value, _target(ref, self.root), path)

    @staticmethod
    def _type(value: object, names: object, _schema: dict, path: str) -> Iterator[SchemaValidationError]:
        allowed = names if isinstance(names, list) else [names]
        if not any(_type_matches(str(name), value) for name in allowed):
            yield SchemaValidationError(path, f"{_describe(value)} is not of type {' or '.join(map(str, allowed))}")

    @staticmethod
    def _enum(value: object, options: object, _schema: dict, path: str) -> Iterator[SchemaValidationError]:
        if not isinstance(options, list):
            raise SchemaError("enum must be a list")
        if _canonical(value) not in {_canonical(option) for option in options}:
            yield SchemaValidationError(path, f"{_describe(value)} is not one of {_describe(options)}")

    @staticmethod
    def _const(value: object, expected: object, _schema: dict, path: str) -> Iterator[SchemaValidationError]:
        if _canonical(value) != _canonical(expected):
            yield SchemaValidationError(path, f"{_describe(value)} is not {_describe(expected)}")

    def _properties(self, value: object, properties: object, _schema: dict,
                    path: str) -> Iterator[SchemaValidationError]:
        if not isinstance(properties, dict):
            raise SchemaError("properties must be an object")
        if isinstance(value, dict):
            for key, child in value.items():
                if key in properties:
                    yield from self.check(child, properties[key], f"{path}.{key}")

    @staticmethod
    def _required(value: object, names: object, _schema: dict, path: str) -> Iterator[SchemaValidationError]:
        if not isinstance(names, list):
            raise SchemaError("required must be a list of property names")
        if isinstance(value, dict):
            for name in names:
                if name not in value:
                    yield SchemaValidationError(path, f"{name!r} is a required property")

    def _additional(self, value: object, allowed: object, schema: dict,
                    path: str) -> Iterator[SchemaValidationError]:
        if not isinstance(value, dict):
            return
        known = schema.get("properties", {})
        for key, child in value.items():
            if key in known:
                continue
            if allowed is False:
                yield SchemaValidationError(path, f"additional property {key!r} is not allowed")
            else:
                yield from self.check(child, allowed, f"{path}.{key}")

    def _items(self, value: object, item_schema: object, _schema: dict,
               path: str) -> Iterator[SchemaValidationError]:
        if isinstance(item_schema, list):
            raise SchemaError("items must be a single schema")
        if isinstance(value, list):
            for index, item in enumerate(value):
                yield from self.check(item, item_schema, f"{path}[{index}]")

    @staticmethod
    def _unique(value: object, unique: object, _schema: dict, path: str) -> Iterator[SchemaValidationError]:
        if unique is True and isinstance(value, list):
            keys = [_canonical(item) for item in value]
            if len(set(keys)) != len(keys):
                yield SchemaValidationError(path, "items are not unique")

    @staticmethod
    def _min_length(value: object, limit: object, _schema: dict, path: str) -> Iterator[SchemaValidationError]:
        if isinstance(value, str) and len(value) < limit:  # type: ignore[operator]
            yield SchemaValidationError(path, f"{_describe(value)} is shorter than {limit}")

    @staticmethod
    def _max_length(value: object, limit: object, _schema: dict, path: str) -> Iterator[SchemaValidationError]:
        if isinstance(value, str) and len(value) > limit:  # type: ignore[operator]
            yield SchemaValidationError(path, f"{_describe(value)} is longer than {limit}")

    @staticmethod
    def _pattern(value: object, pattern: object, _schema: dict, path: str) -> Iterator[SchemaValidationError]:
        if isinstance(value, str) and not re.search(str(pattern), value):
            yield SchemaValidationError(path, f"{_describe(value)} does not match {_describe(pattern)}")

    @staticmethod
    def _minimum(value: object, limit: object, _schema: dict, path: str) -> Iterator[SchemaValidationError]:
        if _type_matches("number", value) and value < limit:  # type: ignore[operator]
            yield SchemaValidationError(path, f"{value} is less than the minimum of {limit}")

    @staticmethod
    def _maximum(value: object, limit: object, _schema: dict, path: str) -> Iterator[SchemaValidationError]:
        if _type_matches("number", value) and value > limit:  # type: ignore[operator]
            yield SchemaValidationError(path, f"{value} is greater than the maximum of {limit}")

    def _one_of(self, value: object, options: object, _schema: dict, path: str) -> Iterator[SchemaValidationError]:
        if not isinstance(options, list):
            raise SchemaError("oneOf must be a list of schemas")
        matches = sum(1 for option in options if next(self.check(value, option, path), None) is None)
        if matches != 1:
            yield SchemaValidationError(path, f"{_describe(value)} matches {matches} of the oneOf schemas, not one")

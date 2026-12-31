import dataclasses
import logging
from collections.abc import Callable, Mapping
from enum import Enum

import fastsimdjson
import structlog
from structlog.processors import CallsiteParameter
from structlog.typing import EventDict


try:
    from pydantic import BaseModel
except ImportError:
    BaseModel = None

try:
    from django.utils.functional import SimpleLazyObject, empty
except ImportError:
    SimpleLazyObject = None

# Inspect a default logging library record so we can find out which keys on a LogRecord are 'extra' and not default ones.
_LOG_RECORD_KEYS = set(logging.LogRecord("name", 0, "pathname", 0, "msg", (), None).__dict__.keys())


def add_flattened_extra(_, __, event_dict: dict) -> dict:  # ruff: ignore[unannotated-parameter]
    """Include the content of 'extra' in the output log, flattened the attributes."""
    if event_dict.get("_from_structlog"):
        # Coming from structlog logging call
        extra = event_dict.pop("extra", {})
        event_dict.update(extra)
    else:
        # Coming from standard logging call
        record = event_dict.get("_record")
        if record is not None:
            event_dict.update({k: v for k, v in record.__dict__.items() if k not in _LOG_RECORD_KEYS})

    return event_dict


def _merge_pathname_lineno_function_to_location(logger: structlog.BoundLogger, name: str, event_dict: dict) -> dict:  # ruff: ignore[unused-function-parameter]
    """Add the source of the log as a single attribute."""
    pathname = event_dict.pop(CallsiteParameter.PATHNAME.value, None)
    lineno = event_dict.pop(CallsiteParameter.LINENO.value, None)
    func_name = event_dict.pop(CallsiteParameter.FUNC_NAME.value, None)
    event_dict["location"] = f"{pathname}:{lineno}({func_name})"
    return event_dict


def _stringify_key(key: object) -> object:
    """Convert a dict key to a string, unless it is a type which OPT_NON_STR_KEYS supports."""
    if isinstance(key, Enum):
        return _stringify_key(key.value)
    if key is None or isinstance(key, (str, bool, float)):
        return key
    return str(key)


def _stringify_keys(value: object, parent_ids: frozenset[int] = frozenset()) -> object:
    """Convert the keys of all (nested) dicts, so they can be rendered as json."""
    # Leave circular references as is, following them would raise a RecursionError in the code which is logging.
    if id(value) in parent_ids:
        return value
    parent_ids |= {id(value)}

    if isinstance(value, dict):
        return {_stringify_key(k): _stringify_keys(v, parent_ids) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_stringify_keys(item, parent_ids) for item in value]
    return value


def render_fastsimdjson(logger: structlog.BoundLogger, name: str, event_dict: dict) -> str:  # ruff: ignore[unused-function-parameter]
    """Render the event_dict as a json string using fastsimdjson."""
    try:
        return fastsimdjson.dumpb(event_dict, default=repr).decode()
    except TypeError:
        # Most likely a dict with keys which are not strings. Only handle those when needed, since it is slower.
        return fastsimdjson.dumpb(
            _stringify_keys(event_dict), default=repr, option=fastsimdjson.OPT_NON_STR_KEYS
        ).decode()


class FieldsAdder:
    """Add static fields to each event dict.

    E.g. you can configure it to add {"service": "my-service", "env": "production"} to each log at program startup,
    instead of having to configure them on every logger.
    """

    def __init__(self, data: dict):  # ruff: ignore[noqa-comments]
        self.data = data

    def __call__(self, logger: logging.Logger, name: str, event_dict: EventDict) -> EventDict:  # ruff: ignore[unused-method-parameter]
        event_dict.update(self.data)
        return event_dict


class FieldDropper:
    """Drop fields from the event dict if present."""

    def __init__(self, fields: list):  # ruff: ignore[noqa-comments]
        self.fields = fields

    def __call__(self, logger: logging.Logger, name: str, event_dict: EventDict) -> EventDict:  # ruff: ignore[unused-method-parameter]
        for field in self.fields:
            event_dict.pop(field, None)
        return event_dict


class FieldRenamer:
    """Rename fields in the event dict."""

    def __init__(self, enable: bool, name_from: str, name_to: str):  # ruff: ignore[noqa-comments]
        self.enable = enable
        self.name_from = name_from
        self.name_to = name_to

    def __call__(self, logger: logging.Logger, name: str, event_dict: EventDict) -> EventDict:  # ruff: ignore[unused-method-parameter]
        if self.enable and self.name_from in event_dict:
            event_dict[self.name_to] = event_dict.pop(self.name_from)

        return event_dict


class ObjectToDictTransformer:
    """Support dumping some specific objects as dicts, so they are better serialized as dicts instead of using their default string representation.

    This also applies to objects nested inside lists, sets and dicts. Sets are converted to lists, because dicts are not hashable.
    """

    def __init__(self, *args, **kwargs):  # ruff: ignore[noqa-comments]
        pass

    def __call__(self, logger: logging.Logger, name: str, event_dict: EventDict) -> EventDict:  # ruff: ignore[unused-method-parameter]
        for key, value in list(event_dict.items()):
            event_dict[key] = self._transform(value)
        return event_dict

    def _transform(self, value: object, parent_ids: frozenset[int] = frozenset()) -> object:
        if SimpleLazyObject is not None and isinstance(value, SimpleLazyObject):
            # In case we have a wrapper but it is already evaluated, we want to use the wrapped value instead of the wrapper.
            # If it is not evaluated, we don't want to evaluate it ourselves but keep it lazy-wrapped, so we just leave it as is.
            return value if value._wrapped is empty else value._wrapped  # ruff:ignore[private-member-access]
        if BaseModel is not None and isinstance(value, BaseModel):
            return value.model_dump(mode="json")

        # Leave circular references as is, following them would raise a RecursionError in the code which is logging.
        if id(value) in parent_ids:
            return value
        parent_ids |= {id(value)}

        if dataclasses.is_dataclass(value) and not isinstance(value, (type, Mapping)):
            value = dataclasses.asdict(value)
        if isinstance(value, Mapping):
            return {k: self._transform(v, parent_ids) for k, v in value.items()}
        # Tuples are not converted: structlog uses those internally for exc_info and positional_args, which should stay as is.
        if isinstance(value, (list, set, frozenset)):
            return [self._transform(item, parent_ids) for item in value]
        return value


class FieldTransformer:
    """Transform a field in the event dict using a provided function."""

    def __init__(self, enable: bool, field_name: str, transform_function: Callable):  # ruff: ignore[noqa-comments]
        self.enable = enable
        self.field_name = field_name
        self.transform_function = transform_function

    def __call__(self, logger: logging.Logger, name: str, event_dict: EventDict) -> EventDict:  # ruff: ignore[unused-method-parameter]
        if self.enable and self.field_name in event_dict:
            event_dict[self.field_name] = self.transform_function(event_dict[self.field_name])
        return event_dict


def cap_timestamp_to_ms_precision(_, __, event_dict: dict) -> dict:  # ruff: ignore[unannotated-parameter]
    """Cap the timestamp to millisecond precision, dropping the microseconds part."""
    if ts := event_dict.get("timestamp"):
        event_dict['timestamp'] = ts[:-4] + 'Z'
    return event_dict

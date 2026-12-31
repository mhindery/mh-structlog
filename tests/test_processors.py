import datetime as dt
import enum
import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass

import fastsimdjson
import pytest
import structlog
from django.utils.functional import SimpleLazyObject, empty
from pydantic import BaseModel

from mh_structlog.processors import (
    FieldDropper,
    FieldRenamer,
    FieldsAdder,
    FieldTransformer,
    ObjectToDictTransformer,
    add_flattened_extra,
    cap_timestamp_to_ms_precision,
    render_fastsimdjson,
)


test_logger = logging.getLogger("test")


def test_add_flattened_extra_from_structlog_event_dict():
    event_dict = {"_from_structlog": True, "event": "test event", "extra": {"user_id": 123, "session_id": "abc"}}

    result = add_flattened_extra(None, None, event_dict)

    assert result == {"_from_structlog": True, "event": "test event", "user_id": 123, "session_id": "abc"}


def test_cap_timestamp_to_ms_precision():
    event_dict = {"event": "test event", "timestamp": "2024-06-01T12:34:56.789123Z"}

    result = cap_timestamp_to_ms_precision(test_logger, '', event_dict)

    assert result == {"event": "test event", "timestamp": "2024-06-01T12:34:56.789Z"}


def test_add_flattened_extra_from_logging_record():
    class MockRecord:
        def __init__(self):
            # default LogRecord attributes
            self.msg = "test log"
            self.levelname = "INFO"
            # extra attributes
            self.user_id = 456
            self.session_id = "def"

    event_dict = {"_record": MockRecord()}

    result = add_flattened_extra(test_logger, '', event_dict)

    assert result == event_dict | {"user_id": 456, "session_id": "def"}


def test_field_dropper():
    dropper = FieldDropper(fields=["password", "secret"])
    event_dict = {"event": "user login", "user": "alice", "password": "mypassword", "secret": "topsecret"}
    result = dropper(test_logger, '', event_dict)
    assert result == {"event": "user login", "user": "alice"}


def test_field_renamer_enabled():
    renamer = FieldRenamer(enable=True, name_from="old_name", name_to="new_name")
    event_dict = {"event": "data update", "old_name": "value1"}
    result = renamer(test_logger, '', event_dict)
    assert result == {"event": "data update", "new_name": "value1"}


def test_field_adder():
    adder = FieldsAdder(data={"service": "my-service", "env": "production"})
    event_dict = {"event": "startup"}
    result = adder(test_logger, '', event_dict)
    assert result == {"event": "startup", "service": "my-service", "env": "production"}


def test_field_transformer_enabled():
    transformer = FieldTransformer(enable=True, field_name="level", transform_function=lambda v: v.upper())
    event_dict = {"event": "system alert", "level": "warning"}
    result = transformer(test_logger, '', event_dict)
    assert result == {"event": "system alert", "level": "WARNING"}


def test_object_to_dict_transformer_simplelazyobject__not_evaluated():
    def lazy_function():
        return {"id": 123, "name": "alice"}

    obj = SimpleLazyObject(lambda: lazy_function())  # ruff:ignore[unnecessary-lambda]

    transformer = ObjectToDictTransformer()
    event_dict = {"event": "user data", "obj": obj}
    result = transformer(test_logger, '', event_dict)

    # Without evaluation, the object should still be a SimpleLazyObject
    assert isinstance(result['obj'], SimpleLazyObject)

    # Verify it is not evaluated yet
    assert result['obj']._wrapped is empty  # ruff:ignore[private-member-access]

    # After evaluation, it should be converted to a dict
    assert result == {"event": "user data", "obj": {"id": 123, "name": "alice"}}


def test_object_to_dict_transformer_simplelazyobject__evaluated():
    def lazy_function():
        return {"id": 123, "name": "alice"}

    obj = SimpleLazyObject(lambda: lazy_function())  # ruff:ignore[unnecessary-lambda]

    # Force evaluation of the SimpleLazyObject
    _ = obj._setup()
    assert obj._wrapped is not empty

    transformer = ObjectToDictTransformer()
    event_dict = {"event": "user data", "obj": obj}
    result = transformer(test_logger, '', event_dict)

    # After evaluation, the object should be converted to a dict
    assert isinstance(result['obj'], dict)

    # Verify that the SimpleLazyObject has been evaluated
    # The SimpleLazyObject should no longer be present; it should be a dict
    assert not isinstance(result['obj'], SimpleLazyObject)

    # After evaluation, it should be converted to a dict
    assert result == {"event": "user data", "obj": {"id": 123, "name": "alice"}}


def test_object_to_dict_transformer_basemodel():
    class MyModel(BaseModel):
        id: int
        name: str

    obj = MyModel(id=123, name="alice")

    transformer = ObjectToDictTransformer()
    event_dict = {"event": "user data", "obj": obj}
    result = transformer(test_logger, '', event_dict)
    assert result == {"event": "user data", "obj": {"id": 123, "name": "alice"}}


def test_object_to_dict_transformer_mapping():
    class MyModel(dict, Mapping):
        id: int
        name: str

    obj = MyModel(id=123, name="alice")

    transformer = ObjectToDictTransformer()
    event_dict = {"event": "user data", "obj": obj}
    result = transformer(test_logger, '', event_dict)
    assert result == {"event": "user data", "obj": {"id": 123, "name": "alice"}}


def test_object_to_dict_transformer_dataclass():
    @dataclass
    class MyModel:
        id: int
        name: str

    obj = MyModel(id=123, name="alice")

    transformer = ObjectToDictTransformer()
    event_dict = {"event": "user data", "obj": obj}
    result = transformer(test_logger, '', event_dict)
    assert result == {"event": "user data", "obj": {"id": 123, "name": "alice"}}


def test_object_to_dict_transformer_list():
    @dataclass
    class MyDataclass:
        id: int

    class MyModel(BaseModel):
        id: int

    evaluated = SimpleLazyObject(lambda: {"id": 4})
    evaluated._setup()
    not_evaluated = SimpleLazyObject(lambda: {"id": 5})

    objs = [MyDataclass(id=1), MyModel(id=2), [MyDataclass(id=3)], evaluated, not_evaluated, "text", 6, None]
    original = list(objs)

    result = ObjectToDictTransformer()(test_logger, '', {"event": "user data", "objs": objs})

    assert result["objs"][:4] == [{"id": 1}, {"id": 2}, [{"id": 3}], {"id": 4}]
    assert type(result["objs"][3]) is dict
    assert result["objs"][4] is not_evaluated
    assert not_evaluated._wrapped is empty
    assert result["objs"][5:] == ["text", 6, None]

    # The list of the caller is not modified
    assert all(a is b for a, b in zip(objs, original, strict=True))


def test_object_to_dict_transformer_list__dataclass_type():
    """A dataclass itself (not an instance of it) can not be converted to a dict, so it is left as is."""

    @dataclass
    class MyDataclass:
        id: int

    result = ObjectToDictTransformer()(
        test_logger, '', {"event": "user data", "objs": [MyDataclass], "obj": MyDataclass}
    )

    assert result == {"event": "user data", "objs": [MyDataclass], "obj": MyDataclass}


def test_object_to_dict_transformer_tuple():
    """Tuples are left as is, structlog uses them for e.g. exc_info and positional_args."""

    @dataclass
    class MyDataclass:
        id: int

    args = (MyDataclass(id=1),)
    result = ObjectToDictTransformer()(test_logger, '', {"event": "user %s", "positional_args": args})

    assert result["positional_args"] is args


def test_object_to_dict_transformer_set():
    @dataclass(frozen=True)
    class MyDataclass:
        id: int

    event_dict = {"event": "user data", "objs": {MyDataclass(id=1)}, "frozen": frozenset({"a"}), "mixed": {1, 2}}
    result = ObjectToDictTransformer()(test_logger, '', event_dict)

    # Dicts are not hashable, so sets become lists
    assert result["objs"] == [{"id": 1}]
    assert result["frozen"] == ["a"]
    assert isinstance(result["mixed"], list)
    assert sorted(result["mixed"]) == [1, 2]


def test_object_to_dict_transformer_dict():
    @dataclass(frozen=True)
    class MyDataclass:
        id: int

    class MyModel(BaseModel):
        id: int

    @dataclass
    class Wrapper:
        model: MyModel

    data = {"a": MyDataclass(id=1), "b": {"c": [MyModel(id=2)], "d": {MyDataclass(id=3)}}, "e": Wrapper(MyModel(id=4))}
    result = ObjectToDictTransformer()(test_logger, '', {"event": "user data", "data": data})

    assert result["data"] == {"a": {"id": 1}, "b": {"c": [{"id": 2}], "d": [{"id": 3}]}, "e": {"model": {"id": 4}}}

    # The dict of the caller is not modified
    assert data["a"] == MyDataclass(id=1)
    assert data["b"]["c"] == [MyModel(id=2)]


def test_object_to_dict_transformer_circular_reference():
    """A circular reference should not raise an error in the code which is logging."""
    data = {"id": 1}
    data["self"] = data
    items = [1]
    items.append(items)

    result = ObjectToDictTransformer()(test_logger, '', {"event": "user data", "data": data, "items": items})

    assert result["data"]["id"] == 1
    assert result["data"]["self"] is data
    assert result["items"][1] is items


def test_object_to_dict_transformer_repeated_object():
    """An object which is present multiple times without a circular reference is converted everywhere."""

    @dataclass
    class MyDataclass:
        id: int

    shared = [MyDataclass(id=1)]
    result = ObjectToDictTransformer()(test_logger, '', {"event": "user data", "data": {"a": shared, "b": shared}})

    assert result["data"] == {"a": [{"id": 1}], "b": [{"id": 1}]}


class Color(enum.Enum):
    RED = "red"
    POINT = (1, 2)


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("a", "a"),
        (1, "1"),
        (2**70, str(2**70)),
        (1.5, "1.5"),
        (True, "true"),
        (None, "null"),
        (Color.RED, "red"),
        (Color.POINT, "(1, 2)"),
        (uuid.UUID(int=1), "00000000-0000-0000-0000-000000000001"),
        (dt.date(2026, 1, 2), "2026-01-02"),
        ((1, 2), "(1, 2)"),
    ],
)
def test_render_fastsimdjson_dict_keys(key, expected):
    # The second key is one which always needs to be converted to a string, that should not change the result for others.
    for data in ({key: "x"}, {key: "x", b"other": "y"}):
        result = fastsimdjson.loads(render_fastsimdjson(structlog.get_logger(), '', {"a": data, "b": [(data,)]}))

        assert result["a"][expected] == "x"
        assert result["b"][0][0][expected] == "x"


def test_render_fastsimdjson_circular_reference():
    """The logging handlers do not catch a RecursionError, so it would end up in the code which is logging."""
    data = {1: "x"}
    data["self"] = data

    with pytest.raises(TypeError):
        render_fastsimdjson(structlog.get_logger(), '', {"data": data})

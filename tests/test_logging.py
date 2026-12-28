import pathlib
import re
import tempfile

import fastsimdjson
import pytest
from freezegun import freeze_time
from structlog import reset_defaults
from structlog.contextvars import clear_contextvars

from mh_structlog import ERROR, filter_named_logger, get_logger, setup

from .utils import capture_output


@freeze_time("2025-12-11 12:01:02")
def test_setup_twice():
    reset_defaults()
    clear_contextvars()

    with capture_output() as (out, _err):
        setup(
            log_format="json",
            testing_mode=False,
            logging_configs=[filter_named_logger("asyncio", ERROR)],
            timestamp_ms_precision=False,
        )
        setup(
            log_format="json",
            testing_mode=False,
            logging_configs=[filter_named_logger("asyncio", ERROR)],
            timestamp_ms_precision=False,
        )

    data = fastsimdjson.loads(out.getvalue())

    assert data == {
        'level': 'warning',
        'logger': 'mh_structlog',
        'message': 'logging was already configured, so I return and do nothing.',
        'timestamp': '2025-12-11T12:01:02Z',
    }


def test_setup_invalid_params():
    reset_defaults()
    clear_contextvars()
    with pytest.raises(Exception, match="max_frames should be a positive integer."):  # ruff: ignore[pytest-raises-ambiguous-pattern]
        setup(max_frames=-1)

    reset_defaults()
    clear_contextvars()
    with pytest.raises(Exception, match="Unknown logging format requested."):  # ruff: ignore[pytest-raises-ambiguous-pattern]
        setup(log_format='invalid_format')  # ty:ignore[invalid-argument-type]


@freeze_time("2025-12-11 12:01:02")
def test_logging_json():
    reset_defaults()
    clear_contextvars()

    with capture_output() as (out, _err):
        setup(
            log_format="json",
            testing_mode=True,
            logging_configs=[filter_named_logger("asyncio", ERROR)],
            timestamp_ms_precision=False,
        )
        logger = get_logger("test_logger_json")
        logger.info("JSON log message", keyA="valueA", keyB=100)

    data = fastsimdjson.loads(out.getvalue())

    assert isinstance(data, dict)

    assert data == {
        'keyA': 'valueA',
        'keyB': 100,
        'logger': 'test_logger_json',
        'level': 'info',
        'message': 'JSON log message',
        'timestamp': '2025-12-11T12:01:02Z',
    }


@freeze_time("2025-12-11 12:01:02")
def test_logging_console():
    reset_defaults()
    clear_contextvars()

    with capture_output() as (out, _err):
        setup(
            log_format="console",
            testing_mode=True,
            logging_configs=[filter_named_logger("asyncio", ERROR)],
            timestamp_ms_precision=False,
        )
        logger = get_logger("test_logger_console")
        logger.info("Console log message", keyA="valueA", keyB=100)

    data = out.getvalue()
    data = re.sub(r'\x1b\[(;?[0-9]{1,3})+[mGK]', '', data)  # Remove ANSI color codes for testing

    assert (
        data
        == '2025-12-11T12:01:02Z [info     ] Console log message                                                              [test_logger_console] keyA=valueA keyB=100\n'
    )


@freeze_time("2025-12-11 12:01:02")
def test_logging_file_console():
    reset_defaults()
    clear_contextvars()

    with tempfile.NamedTemporaryFile() as fp, capture_output() as (_out, _err):
        setup(
            log_format="console",
            log_file=fp.name,
            log_file_format="console",
            testing_mode=True,
            logging_configs=[filter_named_logger("asyncio", ERROR)],
            timestamp_ms_precision=False,
        )
        logger = get_logger("test_logger_file")

        logger.info("File Info log message", keyA="valueA", keyB=100)
        logger.error("File Error log message", keyC="valueC", keyD=200)

        # fp.close()
        with pathlib.Path(fp.name).open(mode='rb') as f:
            data = f.readlines()

    assert data == [
        b'2025-12-11T12:01:02Z [info     ] File Info log message                                                            [test_logger_file] keyA=valueA keyB=100\n',
        b'2025-12-11T12:01:02Z [error    ] File Error log message                                                           [test_logger_file] keyC=valueC keyD=200\n',
    ]


@freeze_time("2025-12-11 12:01:02")
def test_logging_file_json():
    reset_defaults()
    clear_contextvars()

    with tempfile.NamedTemporaryFile() as fp, capture_output() as (_out, _err):
        setup(
            log_format="console",
            log_file=fp.name,
            log_file_format="json",
            testing_mode=True,
            logging_configs=[filter_named_logger("asyncio", ERROR)],
            timestamp_ms_precision=False,
        )
        logger = get_logger("test_logger_file")

        logger.info("File Info log message", keyA="valueA", keyB=100)
        logger.error("File Error log message", keyC="valueC", keyD=200)

        # fp.close()
        with pathlib.Path(fp.name).open(mode='rb') as f:
            data = f.readlines()

    assert data == [
        b'{"keyA":"valueA","keyB":100,"logger":"test_logger_file","level":"info","timestamp":"2025-12-11T12:01:02Z","message":"File Info log message"}\n',
        b'{"keyC":"valueC","keyD":200,"logger":"test_logger_file","level":"error","timestamp":"2025-12-11T12:01:02Z","message":"File Error log message"}\n',
    ]

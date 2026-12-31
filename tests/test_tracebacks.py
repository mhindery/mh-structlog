import json
import logging
import re
import sys
from collections.abc import Callable

import pytest
from structlog import reset_defaults
from structlog.contextvars import clear_contextvars

from mh_structlog import getLogger, setup
from mh_structlog.config import StructlogLoggingConfigExceptionError

from .utils import capture_output


# Only refer to this by name in functions that raise, since console tracebacks also show source code lines.
SECRET = 'very-secret-value'
MASKED_SECRET = 've***************'


def _fail():
    password = SECRET
    db_password = SECRET
    username = 'some-user'
    raise ValueError(f'failure {len(password + db_password + username)}')


def _fail_chained():
    password = SECRET
    try:
        _fail()
    except ValueError as e:
        raise RuntimeError(f'chained {len(password)}') from e


def _catch(func: Callable) -> Exception:
    try:
        func()
    except Exception as e:  # ruff: ignore[catch-exception-or-base-exception]
        return e
    raise AssertionError('func should have raised')


def _fail_group():
    raise ExceptionGroup('group', [_catch(_fail), _catch(_fail_chained)])  # ruff: ignore[undefined-name]


def _strip_ansi(text: str) -> str:
    return re.sub(r'\x1b\[[0-9;]*m', '', text)


def _log_exception(func: Callable, logger_factory: Callable = getLogger, **kwargs) -> str:
    reset_defaults()
    clear_contextvars()
    with capture_output() as (out, _err):
        setup(testing_mode=True, **kwargs)
        try:
            func()
        except Exception:  # ruff: ignore[catch-exception-or-base-exception]
            logger_factory('test_tracebacks').exception('it failed')
    return _strip_ansi(out.getvalue())


@pytest.mark.parametrize(
    'func',
    [
        _fail,
        _fail_chained,
        pytest.param(
            _fail_group, marks=pytest.mark.skipif(sys.version_info < (3, 11), reason='ExceptionGroup is new in 3.11')
        ),
    ],
)
@pytest.mark.parametrize('log_format', ['console', 'json', 'gcp_json', 'aws_json'])
def test_masked_variables_are_not_logged(serial, log_format, func):
    output = _log_exception(func, log_format=log_format, mask_variables=['password', 'db_password'])

    assert SECRET not in output
    assert MASKED_SECRET in output
    assert 'some-user' in output


@pytest.mark.parametrize('log_format', ['console', 'json'])
def test_variables_are_not_masked_by_default(serial, log_format):
    assert SECRET in _log_exception(_fail, log_format=log_format)


@pytest.mark.parametrize('func', [_fail, _fail_chained, _fail_group])
@pytest.mark.parametrize('mask_variables', [None, ['password']])
@pytest.mark.parametrize('log_format', ['console', 'json', 'gcp_json', 'aws_json'])
def test_local_variables_can_be_disabled(serial, tmp_path, log_format, mask_variables, func):
    log_file = tmp_path / 'test.log'
    stdout = _log_exception(
        func,
        log_format=log_format,
        log_file=log_file,
        log_file_format='json' if log_format == 'console' else 'console',
        mask_variables=mask_variables,
        include_local_variables=False,
    )

    for output in (stdout, _strip_ansi(log_file.read_text())):
        assert 'ValueError' in output
        assert '_fail' in output
        assert SECRET not in output
        assert MASKED_SECRET not in output
        assert '"locals"' not in output
        assert ' locals ' not in output  # title of the box in console tracebacks


@pytest.mark.parametrize(
    ('patterns', 'masked'),
    [
        (['password'], {'password'}),
        (['PassWord'], {'password'}),
        (['*password'], {'password', 'db_password'}),
        (['db_*', 'username'], {'db_password', 'username'}),
        (['pass'], set()),
        ([], set()),
    ],
)
def test_mask_patterns(serial, patterns, masked):
    output = _log_exception(_fail, log_format='json', mask_variables=patterns)

    frame_locals = json.loads(output)['exception'][0]['frames'][-1]['locals']

    assert set(frame_locals) == {'password', 'db_password', 'username'}
    assert {name for name, value in frame_locals.items() if '*' in value} == masked


@pytest.mark.parametrize('use_stdlib_logger', [False, True])
@pytest.mark.parametrize('log_format', ['console', 'json', 'gcp_json'])
@pytest.mark.parametrize('log_file_format', ['console', 'json'])
def test_exception_is_logged_to_stdout_and_file(serial, tmp_path, log_format, log_file_format, use_stdlib_logger):
    """Every output renders the exception in its own format, also when they differ, and masks variables."""
    log_file = tmp_path / 'test.log'
    stdout = _log_exception(
        _fail,
        logger_factory=logging.getLogger if use_stdlib_logger else getLogger,
        log_format=log_format,
        log_file=log_file,
        log_file_format=log_file_format,
        mask_variables=['password', 'db_password'],
    )

    for output, output_format in ((stdout, log_format), (_strip_ansi(log_file.read_text()), log_file_format)):
        assert SECRET not in output
        if output_format == 'console':
            assert 'Traceback (most recent call last)' in output
            assert MASKED_SECRET in output
        else:
            data = json.loads(output)
            assert 'exc_info' not in data
            assert data['exception'][0]['exc_type'] == 'ValueError'
            assert data['exception'][0]['frames'][-1]['locals']['password'] == MASKED_SECRET


class CustomRepr:
    """Has a repr which starts and ends with a quote, but is not a string."""

    def __repr__(self) -> str:
        return "'a', 'b'"


def _fail_with(value: object) -> None:
    password = value
    raise ValueError(f'failure {type(password)}')


@pytest.mark.parametrize(
    ('value', 'expected'),
    [
        ('hunter2', 'hu*****'),
        ("it's", 'it**'),
        ('\n\tab', '\n\t**'),  # escaped characters count as one
        ('abc', 'ab*'),
        ('ab', '**'),
        ('a', '*'),
        (42, '**'),
        ('', ''),
        (123456, '12****'),
        (None, 'No**'),
        (b'hunter2', 'hu*****'),
        (CustomRepr(), "'a******"),
        ('x' * 200, 'xx' + '*' * 78),  # values are truncated to 80 characters
        ({'key': 'hunter2'}, "{'" + '*' * 16),
    ],
)
def test_mask_keeps_first_two_characters(serial, value, expected):
    output = _log_exception(lambda: _fail_with(value), log_format='json', mask_variables=['password'])

    assert json.loads(output)['exception'][0]['frames'][-1]['locals']['password'] == expected


@pytest.mark.parametrize(
    ('value', 'expected'),
    [('hunter2', 'password = hu*****\n'), (['hunter2', 'hunter3'], "password = ['" + '*' * 20 + '\n')],
)
def test_mask_keeps_first_two_characters_console(serial, value, expected):
    output = _log_exception(lambda: _fail_with(value), log_format='console', mask_variables=['password'])

    assert expected in re.sub(r'[ │]+\n', '\n', output)


def _recurse(depth: int) -> None:
    if depth == 0:
        raise ValueError('too deep')
    _recurse(depth - 1)


@pytest.mark.parametrize(
    ('max_frames', 'expected'),
    [
        (4, ['_log_exception', '<lambda>', 'Skipped frames: 8', '_recurse', '_recurse']),
        (1, ['_log_exception', 'Skipped frames: 10', '_recurse']),  # at least the first and last frame are kept
        (100, ['_log_exception', '<lambda>', *['_recurse'] * 10]),
    ],
)
def test_max_frames_json(serial, max_frames, expected):
    output = _log_exception(lambda: _recurse(9), log_format='json', max_frames=max_frames)

    frames = json.loads(output)['exception'][0]['frames']

    assert [frame['name'] for frame in frames] == expected
    assert frames[-1]['locals'] == {'depth': '0'}


def test_max_frames_default(serial):
    output = _log_exception(lambda: _recurse(99), log_format='json')

    frames = json.loads(output)['exception'][0]['frames']

    assert len(frames) == 8 + 1 + 8
    assert frames[8]['name'].startswith('Skipped frames')


def test_mask_variables_rejects_string(serial):
    """A plain string would be treated as a list of characters and silently mask nothing."""
    with pytest.raises(StructlogLoggingConfigExceptionError, match='mask_variables'):
        setup(testing_mode=True, mask_variables='password')  # ty: ignore[invalid-argument-type]

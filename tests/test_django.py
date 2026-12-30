import asyncio
from unittest.mock import AsyncMock

import fastsimdjson
import pytest
from django.http import HttpRequest, HttpResponse
from freezegun import freeze_time

import mh_structlog
from mh_structlog import filter_named_logger, setup
from mh_structlog.config import StructlogLoggingConfigExceptionError
from mh_structlog.django import a_get_fields_to_log, get_fields_to_log

from .utils import capture_output


def test_get_fields_to_log_json_format(django_settings, serial):
    setup(log_format='json', testing_mode=True)

    request = HttpRequest()
    request.method = "GET"
    request.build_absolute_uri = lambda: "http://testserver/test-path"  # ty: ignore[invalid-assignment]
    request.META = {"HTTP_USER_AGENT": "TestAgent", "REMOTE_ADDR": "192.0.2.1"}

    class Response:
        status_code = 200
        headers = {"Content-Length": "1234"}

    response = Response()
    latency_ms = 150

    fields = get_fields_to_log(request, response, latency_ms)  # ty: ignore[invalid-argument-type]

    assert fields == {
        "latency_ms": 150,
        "method": "GET",
        "status": 200,
        "referrer": '',
        'request_user_id': None,
        'ip_address': '192.0.2.1',
    }


def test_get_fields_to_log_gcp_json_format(django_settings, serial):
    setup(log_format='gcp_json', testing_mode=True)

    request = HttpRequest()
    request.method = "GET"
    request.build_absolute_uri = lambda: "http://testserver/test-path"  # ty: ignore[invalid-assignment]
    request.META = {"HTTP_USER_AGENT": "TestAgent", "REMOTE_ADDR": "192.0.2.1"}

    class Response:
        status_code = 200
        headers = {"Content-Length": "1234"}

    response = Response()
    latency_ms = 150

    fields = get_fields_to_log(request, response, latency_ms)  # ty: ignore[invalid-argument-type]

    assert fields == {
        "latency_ms": 150,
        "method": "GET",
        "status": 200,
        "referrer": '',
        'request_user_id': None,
        'ip_address': '192.0.2.1',
        'httpRequest': {
            'latency': '0.15s',
            'remoteIp': '192.0.2.1',
            'requestMethod': 'GET',
            'requestUrl': 'http://testserver/test-path',
            'responseSize': '1234',
            'status': 200,
            'userAgent': 'TestAgent',
        },
    }


def test_get_fields_to_log_standard_format_with_user(django_settings, serial):
    setup(log_format='json', testing_mode=True)

    class User:
        def __init__(self, id):  # ruff: ignore[builtin-parameter-shadowing]
            self.id = id

        @property
        def is_authenticated(self):
            return True

    request = HttpRequest()
    request.method = "GET"
    request.build_absolute_uri = lambda: "http://testserver/test-path"  # ty: ignore[invalid-assignment]
    request.META = {"HTTP_USER_AGENT": "TestAgent", "REMOTE_ADDR": "192.0.2.1"}
    request.user = User(id=42)  # ty: ignore[missing-attribute]

    class Response:
        status_code = 200
        headers = {"Content-Length": "1234"}

    response = Response()
    latency_ms = 150

    fields = get_fields_to_log(request, response, latency_ms)  # ty: ignore[invalid-argument-type]

    assert fields == {
        "latency_ms": 150,
        "method": "GET",
        "status": 200,
        "referrer": '',
        'request_user_id': 42,
        'ip_address': '192.0.2.1',
    }


async def a_test_get_fields_to_log_standard_format_with_user(django_settings, serial):
    setup(log_format='json', testing_mode=True)

    class User:
        def __init__(self, id):  # ruff: ignore[builtin-parameter-shadowing]
            self.id = id

        @property
        def is_authenticated(self):
            return True

    request = HttpRequest()
    request.method = "GET"
    request.build_absolute_uri = lambda: "http://testserver/test-path"  # ty: ignore[invalid-assignment]
    request.META = {"HTTP_USER_AGENT": "TestAgent", "REMOTE_ADDR": "192.0.2.1"}
    request.user = User(id=42)  # ty: ignore[missing-attribute]

    class Response:
        status_code = 200
        headers = {"Content-Length": "1234"}

    response = Response()
    latency_ms = 150

    fields = await a_get_fields_to_log(request, response, latency_ms)  # ty: ignore[invalid-argument-type]

    assert fields == {
        "latency_ms": 150,
        "method": "GET",
        "status": 200,
        "referrer": '',
        'request_user_id': 42,
        'ip_address': '192.0.2.1',
    }


@pytest.mark.parametrize('use_async', [False, True])
@pytest.mark.parametrize('log_format', ['console', 'json', 'aws_json', 'gcp_json'])
def test_get_fields_to_log_ip_address(django_settings, serial, log_format, use_async):
    """The ip address is logged by both variants, for every format except console."""
    setup(log_format=log_format, testing_mode=True)

    class AnonymousUser:
        is_authenticated = False

    request = HttpRequest()
    request.method = "GET"
    request.build_absolute_uri = lambda: "http://testserver/test-path"  # ty: ignore[invalid-assignment]
    request.META = {"REMOTE_ADDR": "192.0.2.1"}
    request.auser = AsyncMock(return_value=AnonymousUser())  # ty: ignore[invalid-assignment]

    response = HttpResponse()

    if use_async:
        fields = asyncio.run(a_get_fields_to_log(request, response, 150))
    else:
        fields = get_fields_to_log(request, response, 150)

    if log_format == 'console':
        assert 'ip_address' not in fields
    else:
        assert fields['ip_address'] == '192.0.2.1'

    if log_format == 'gcp_json':
        assert fields['httpRequest']['remoteIp'] == '192.0.2.1'


@pytest.mark.parametrize(
    ('trusted_proxy_count', 'forwarded_for', 'expected'),
    [
        (0, '198.51.100.7', '192.0.2.1'),  # default: the header is ignored
        (1, '198.51.100.7', '198.51.100.7'),
        (1, '203.0.113.66, 198.51.100.7', '198.51.100.7'),  # spoofed entry on the left is ignored
        (2, '203.0.113.66, 198.51.100.7, 10.0.0.1', '198.51.100.7'),
        (2, '198.51.100.7', '192.0.2.1'),  # fewer entries than trusted proxies
        (1, '', '192.0.2.1'),
        (1, None, '192.0.2.1'),
        (1, '198.51.100.7, ', '192.0.2.1'),  # selected entry is empty
        (1, '2001:db8::1', '2001:db8::1'),
    ],
)
def test_ip_address_trusted_proxy_count(django_settings, serial, trusted_proxy_count, forwarded_for, expected):
    setup(log_format='gcp_json', testing_mode=True, trusted_proxy_count=trusted_proxy_count)

    request = HttpRequest()
    request.method = "GET"
    request.build_absolute_uri = lambda: "http://testserver/test-path"  # ty: ignore[invalid-assignment]
    request.META = {"REMOTE_ADDR": "192.0.2.1"}
    if forwarded_for is not None:
        request.META["HTTP_X_FORWARDED_FOR"] = forwarded_for

    fields = get_fields_to_log(request, HttpResponse(), 150)

    assert fields['ip_address'] == expected
    assert fields['httpRequest']['remoteIp'] == expected


def test_trusted_proxy_count_resets_to_default(django_settings, serial):
    setup(log_format='json', testing_mode=True, trusted_proxy_count=1)
    setup(log_format='json', testing_mode=True)

    request = HttpRequest()
    request.META = {"REMOTE_ADDR": "192.0.2.1", "HTTP_X_FORWARDED_FOR": "198.51.100.7"}

    assert get_fields_to_log(request, HttpResponse(), 150)['ip_address'] == '192.0.2.1'


def test_negative_trusted_proxy_count_is_rejected(serial):
    with pytest.raises(StructlogLoggingConfigExceptionError):
        setup(log_format='json', testing_mode=True, trusted_proxy_count=-1)


@freeze_time("2025-12-11 12:01:02")
def test_middleware_on_request(django_settings, settings, serial, client):
    settings.MIDDLEWARE = ["mh_structlog.django.StructLogAccessLoggingMiddleware"]

    with capture_output() as (out, _err):
        setup(testing_mode=True, log_format='json', global_filter_level=mh_structlog.INFO)
        response = client.get("/")
        assert response.status_code == 200

    data = fastsimdjson.loads(out.getvalue())

    assert data == {
        'ip_address': '127.0.0.1',
        'latency_ms': 0,
        'level': 'info',
        'logger': 'mh_structlog.django.access',
        'message': '/',
        'method': 'GET',
        'referrer': '',
        'request_user_id': None,
        'status': 200,
        'timestamp': '2025-12-11T12:01Z',
    }


@freeze_time("2025-12-11 12:01:02")
def test_middleware_on_notfound(django_settings, settings, serial, client):
    settings.MIDDLEWARE = ["mh_structlog.django.StructLogAccessLoggingMiddleware"]

    with capture_output() as (out, _err):
        setup(
            testing_mode=True,
            log_format='json',
            global_filter_level=mh_structlog.INFO,
            logging_configs=[filter_named_logger('django', level=mh_structlog.ERROR)],
        )
        response = client.get("notfound")
        assert response.status_code == 404

    data = fastsimdjson.loads(out.getvalue())

    assert data == {
        'ip_address': '127.0.0.1',
        'latency_ms': 0,
        'level': 'warning',
        'logger': 'mh_structlog.django.access',
        'message': '/notfound',
        'method': 'GET',
        'referrer': '',
        'request_user_id': None,
        'status': 404,
        'timestamp': '2025-12-11T12:01Z',
    }

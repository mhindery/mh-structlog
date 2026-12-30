import time

import structlog
from asgiref.sync import iscoroutinefunction
from django.http import HttpRequest, HttpResponse
from django.http.response import HttpResponseRedirectBase
from django.utils.decorators import sync_and_async_middleware

from mh_structlog import config  # ruff: ignore[noqa-comments]


logger = structlog.getLogger("mh_structlog.django.access")


def get_ip_address(request: HttpRequest) -> str:
    """Determine the client IP address of a request.

    By default this is REMOTE_ADDR, the address of the direct connection. When `trusted_proxy_count` is configured in
    `setup()`, it is read from X-Forwarded-For instead. Every proxy appends the address it received the request from, so
    only the last `trusted_proxy_count` entries are reliable; anything before those can be spoofed by the client.
    Falls back to REMOTE_ADDR if the header does not contain enough entries.
    """
    if config.TRUSTED_PROXY_COUNT > 0:
        forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '').split(',')
        if len(forwarded_for) >= config.TRUSTED_PROXY_COUNT and (
            ip_address := forwarded_for[-config.TRUSTED_PROXY_COUNT].strip()
        ):
            return ip_address

    return request.META.get('REMOTE_ADDR', '')


async def a_get_fields_to_log(request: HttpRequest, response: HttpResponse, latency_ms: int) -> dict:
    """Extracts fields to log from the request object.

    The IP address is included for all log formats except console, see `get_ip_address` for how it is determined.
    """

    request_user_id = None
    if (user := await request.auser()).is_authenticated:  # ty: ignore[missing-attribute]
        request_user_id = user.id

    fields_to_log = {
        'latency_ms': latency_ms,
        'method': request.method,
        'status': response.status_code,
        'referrer': request.headers.get('Referer', ''),
        'request_user_id': request_user_id,
    }

    if isinstance(response, HttpResponseRedirectBase):
        fields_to_log['redirect_url'] = response['Location']

    if config.SELECTED_LOG_FORMAT != 'console':
        fields_to_log['ip_address'] = get_ip_address(request)

    if config.SELECTED_LOG_FORMAT == 'gcp_json':
        fields_to_log['httpRequest'] = {
            'requestMethod': request.method,
            'requestUrl': request.build_absolute_uri(),
            'status': response.status_code,
            'latency': f"{latency_ms / 1000}s",
            "userAgent": request.headers.get('User-Agent', ''),
            "remoteIp": fields_to_log['ip_address'],
            "responseSize": str(response.headers.get('Content-Length', 0)),
        }

    return fields_to_log


def get_fields_to_log(request: HttpRequest, response: HttpResponse, latency_ms: int) -> dict:
    """Extracts fields to log from the request object.

    The IP address is included for all log formats except console, see `get_ip_address` for how it is determined.
    """

    request_user_id = None
    if hasattr(request, 'user') and request.user.is_authenticated:  # ty: ignore[missing-attribute]
        request_user_id = request.user.id  # ty: ignore[missing-attribute]

    fields_to_log = {
        'latency_ms': latency_ms,
        'method': request.method,
        'status': response.status_code,
        'referrer': request.headers.get('Referer', ''),
        'request_user_id': request_user_id,
    }

    if isinstance(response, HttpResponseRedirectBase):
        fields_to_log['redirect_url'] = response['Location']

    if config.SELECTED_LOG_FORMAT != 'console':
        fields_to_log['ip_address'] = get_ip_address(request)

    if config.SELECTED_LOG_FORMAT == 'gcp_json':
        fields_to_log['httpRequest'] = {
            'requestMethod': request.method,
            'requestUrl': request.build_absolute_uri(),
            'status': response.status_code,
            'latency': f"{latency_ms / 1000}s",
            "userAgent": request.headers.get('User-Agent', ''),
            "remoteIp": fields_to_log['ip_address'],
            "responseSize": str(response.headers.get('Content-Length', 0)),
        }

    return fields_to_log


@sync_and_async_middleware
def StructLogAccessLoggingMiddleware(get_response):  # ruff: ignore[non-lowercase-function-name]
    """Middleware that logs access requests with some extra fields as structured logs."""

    # On Python 3.12+ asgiref already uses inspect.iscoroutinefunction. Do not use that one directly: on Python 3.11, it does
    # not recognize the async middleware classes of Django.
    if iscoroutinefunction(get_response):  # ty: ignore[deprecated]

        async def middleware(request):
            start = time.time()
            response = await get_response(request)
            end = time.time()

            latency_ms = int(1000 * (end - start))
            fields_to_log = await a_get_fields_to_log(request, response, latency_ms)

            # in case Sentry is enabled, prevent logging to it.
            # The actual exception will be logged if necessary somewhere else, but the response access log to the client should not be on there.

            if response.status_code >= 500:  # ruff: ignore[magic-value-comparison]
                await logger.aerror(request.get_full_path(), sentry_skip=True, **fields_to_log)
            elif response.status_code >= 400:  # ruff: ignore[magic-value-comparison]
                await logger.awarning(request.get_full_path(), sentry_skip=True, **fields_to_log)
            else:
                await logger.ainfo(request.get_full_path(), **fields_to_log)

            return response

    else:

        def middleware(request):
            start = time.time()
            response = get_response(request)
            end = time.time()

            latency_ms = int(1000 * (end - start))
            fields_to_log = get_fields_to_log(request, response, latency_ms)

            # in case Sentry is enabled, prevent logging to it.
            # The actual exception will be logged if necessary somewhere else, but the response access log to the client should not be on there.

            if response.status_code >= 500:  # ruff: ignore[magic-value-comparison]
                logger.error(request.get_full_path(), sentry_skip=True, **fields_to_log)
            elif response.status_code >= 400:  # ruff: ignore[magic-value-comparison]
                logger.warning(request.get_full_path(), sentry_skip=True, **fields_to_log)
            else:
                logger.info(request.get_full_path(), **fields_to_log)

            return response

    return middleware

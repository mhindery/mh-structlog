# MH-Structlog

This package is used to setup the python logging system in combination with structlog. It configures both structlog and the standard library logging module, so your code can either use a structlog logger (which is recommended) or keep working with the standard logging library. This way all third-party packages that are producing logs (which use the stdlib logging module) will follow your logging setup and you will always output structured logging.

It is a fairly opinionated setup but has some configuration options to influence the behaviour. The two output log formats are either pretty-printing (for interactive views) or json. It includes optional reporting to Sentry, and can also log to a file.

## Installation

```shell
pip install mh_structlog
```

Optional extras are available for the integrations:

| Extra | Needed for |
| --- | --- |
| `mh_structlog[django]` | The [Django access log middleware](#django-access-logs) |
| `mh_structlog[aws]` | Binding the AWS Lambda context to your logs |
| `mh_structlog[sentry]` | Reporting to Sentry with [`sentry_config`](#sentry_config) |

## Usage

This library should behave mostly as a drop-in import instead of the logging library import.

So instead of

```python
import logging

logger = logging.getLogger(__name__)

logger.info('hey')
```

you can do

```python
import mh_structlog as logging

logging.setup()  # necessary once at program startup, see below

logger = logging.getLogger(__name__)

logger.info('hey')
```

One big advantage of using the structlog logger over the stdlib logging one, is that you can pass arbitrary keyword arguments to our loggers when producing logs. E.g.

```python
import mh_structlog as logging

logging.setup(log_format='json')

logger = logging.getLogger('shop')

logger.info('some message', hey='ho', a_list=[1, 2, 3])
```

```json
{"hey":"ho","a_list":[1,2,3],"logger":"shop","level":"info","timestamp":"2026-12-31T10:14:40.742Z","message":"some message"}
```

These extra key-value pairs will be included in the produced logs; either pretty-printed to the console or as data in the json entries.

## Configuration via `setup()`

To configure your logging, call the `setup` function once, as early as possible in your program execution. This function configures all loggers. It works out of the box with sane defaults: it pretty-prints to stdout when running in an interactive terminal, and outputs json otherwise.

All arguments are optional:

| Argument | Default | Purpose |
| --- | --- | --- |
| [`log_format`](#log_format) | `None` (detect) | Output format on stdout |
| [`logging_configs`](#logging_configs) | `None` | Extra stdlib logging config, e.g. to silence specific loggers |
| [`include_source_location`](#include_source_location) | `False` | Add the file, function and line which produced the log |
| [`global_filter_level`](#global_filter_level) | `None` (log everything) | Minimum level for all loggers |
| [`log_file`](#log_file) | `None` | Also write logs to this file |
| [`log_file_format`](#log_file_format) | `None` (detect) | Output format in the log file |
| [`testing_mode`](#testing_mode) | `False` | Allow calling `setup()` multiple times |
| [`max_frames`](#max_frames) | `16` | Maximum number of frames in logged stacktraces |
| [`sentry_config`](#sentry_config) | `None` | Report logs to Sentry |
| [`additional_processors`](#additional_processors) | `None` | Extra structlog processors, e.g. to add fields to every log |
| [`timestamp_ms_precision`](#timestamp_ms_precision) | `True` | Milliseconds instead of microseconds in timestamps |
| [`dump_objects_as_dict`](#dump_objects_as_dict) | `True` | Log dataclasses and Pydantic models as json objects |
| [`trusted_proxy_count`](#trusted_proxy_count) | `0` | Determine the client IP behind proxies in Django access logs |
| [`mask_variables`](#mask_variables) | `None` | Mask sensitive local variables in stacktraces |
| [`include_local_variables`](#include_local_variables) | `True` | Include local variables in stacktraces |

Two environment variables can be used to configure logging without changing code. An explicitly passed argument takes precedence over them.

| Environment variable | Used when this argument is not passed | Values |
| --- | --- | --- |
| `LOG_FORMAT` | `log_format` | `console`, `json`, `gcp_json` or `aws_json` |
| `LOG_LEVEL` | `global_filter_level` | A level name, e.g. `WARNING` (case-insensitive) |

Invalid argument values raise a `StructlogLoggingConfigExceptionError`. In the output examples below, the colors of the `console` format are not visible.

### `log_format`

The format of the logs on stdout: `'console'`, `'json'`, `'gcp_json'` or `'aws_json'`.

```python
import mh_structlog as logging

logging.setup(log_format='console')

logging.getLogger('shop').warning('order placed', order_id=42)
```

The output for each of the formats:

`console`: pretty-printed and colored, for interactive use.

```text
2026-12-31T10:14:40.553Z [warning  ] order placed                                                                     [shop] order_id=42
```

`json`: one json object per line.

```json
{"order_id":42,"logger":"shop","level":"warning","timestamp":"2026-12-31T10:14:40.742Z","message":"order placed"}
```

`gcp_json`: like `json`, but the level is in the `severity` field which Google Cloud Logging expects.

```json
{"order_id":42,"logger":"shop","timestamp":"2026-12-31T10:14:40.953Z","message":"order placed","severity":"warning"}
```

`aws_json`: like `json`, but with the level in uppercase.

```json
{"order_id":42,"logger":"shop","level":"WARNING","timestamp":"2026-12-31T10:14:41.154Z","message":"order placed"}
```

When not specified, the format is taken from the `LOG_FORMAT` environment variable. If that is not set either, it is `console` in an interactive terminal and `json` otherwise. A `json` format chosen in one of these ways becomes `gcp_json` if the environment variable `GCP_PROJECT` is set, or else `aws_json` if `AWS_REGION` is set.

### `logging_configs`

A list of dicts with extra configuration for the standard library, using the `loggers`, `handlers`, `formatters` and `filters` keys of the [`logging.config` dictionary schema](https://docs.python.org/3/library/logging.config.html#logging-config-dictschema). The helper `filter_named_logger` creates such a dict to set the minimum level of one named logger, for example to silence a noisy library.

```python
import mh_structlog as logging

logging.setup(
    log_format='json',
    logging_configs=[
        # Only log warnings and up for this logger
        logging.filter_named_logger('noisy_library', logging.WARNING),
        # Send the logs of this logger to a separate file only
        {
            'handlers': {'audit_file': {'class': 'logging.FileHandler', 'filename': 'audit.log'}},
            'loggers': {'audit': {'handlers': ['audit_file'], 'level': 'INFO', 'propagate': False}},
        },
    ],
)

logging.getLogger('noisy_library').info('connection opened')  # not logged
logging.getLogger('noisy_library').warning('connection lost')
logging.getLogger('shop').info('order placed')
logging.getLogger('audit').info('user logged in')  # only in audit.log
```

```json
{"logger":"noisy_library","level":"warning","timestamp":"2026-12-31T10:14:43.175Z","message":"connection lost"}
{"logger":"shop","level":"info","timestamp":"2026-12-31T10:14:43.175Z","message":"order placed"}
```

Loggers without `handlers` use the handlers of this package, and handlers without a `formatter` use its formatter. A few things to be aware of:

- When you specify a `level` for a logger yourself, also set `'propagate': False`. Otherwise its logs are handled by the root logger as well and appear twice. `filter_named_logger` does this for you.
- A named logger can not log below the `global_filter_level`, only be more restrictive.
- The root logger and the formatters of this package can not be overridden.

### `include_source_location`

Add the location in the code which produced the log, as the fields `pathname`, `func_name` and `lineno`.

```python
import mh_structlog as logging

logging.setup(log_format='json', include_source_location=True)


def place_order():
    logging.getLogger('shop').info('order placed')


place_order()
```

```json
{"logger":"shop","level":"info","timestamp":"2026-12-31T10:14:43.648Z","pathname":"/app/main.py","func_name":"place_order","lineno":7,"message":"order placed"}
```

### `global_filter_level`

Drop all logs below this level, for every logger. This includes the logs of third-party packages.

```python
import mh_structlog as logging

logging.setup(log_format='json', global_filter_level=logging.WARNING)

logging.getLogger('shop').info('cart updated')  # not logged
logging.getLogger('shop').error('payment failed')
```

```json
{"logger":"shop","level":"error","timestamp":"2026-12-31T10:14:42.948Z","message":"payment failed"}
```

When not specified, the level is taken from the `LOG_LEVEL` environment variable. If that is not set either, everything is logged. To filter a single logger, see [`logging_configs`](#logging_configs).

### `log_file`

Write the logs to this file, in addition to stdout. Missing parent directories are created, and logs are appended if the file already exists.

Two logger names are special when you want to use only one of both outputs: `file` logs only to the file, and `stdout` logs only to stdout.

```python
import mh_structlog as logging

logging.setup(log_format='json', log_file='logs/app.log', log_file_format='json')

logging.getLogger('shop').info('order placed')
logging.getLogger('stdout').info('only on stdout')
logging.getLogger('file').info('only in the file')
```

On stdout:

```json
{"logger":"shop","level":"info","timestamp":"2026-12-31T10:14:44.094Z","message":"order placed"}
{"logger":"stdout","level":"info","timestamp":"2026-12-31T10:14:44.095Z","message":"only on stdout"}
```

In `logs/app.log`:

```json
{"logger":"shop","level":"info","timestamp":"2026-12-31T10:14:44.094Z","message":"order placed"}
{"logger":"file","level":"info","timestamp":"2026-12-31T10:14:44.095Z","message":"only in the file"}
```

### `log_file_format`

The format of the logs in the [`log_file`](#log_file): `'console'` (without colors) or `'json'`. It can differ from the format on stdout.

```python
import mh_structlog as logging

logging.setup(log_format='json', log_file='app.log', log_file_format='console')

logging.getLogger('shop').info('order placed', order_id=42)
```

On stdout:

```json
{"order_id":42,"logger":"shop","level":"info","timestamp":"2026-12-31T10:14:44.094Z","message":"order placed"}
```

In `app.log`:

```text
2026-12-31T10:14:44.094Z [info     ] order placed                                                                     [shop] order_id=42
```

When not specified, it is `console` in an interactive terminal and `json` otherwise, regardless of the `log_format`. With a `log_format` of `gcp_json` or `aws_json`, a `json` log file has the same changes to the level field as stdout.

### `testing_mode`

By default, only the first call to `setup()` has an effect and later ones log a warning. With `testing_mode=True`, the logging is reconfigured on every call. This is meant for tests which need different configurations. It also disables the caching of loggers, so do not use it in production.

```python
import mh_structlog as logging

logging.setup(log_format='json')

logging.setup(log_format='aws_json')  # ignored
logging.getLogger('shop').info('order placed')

logging.setup(log_format='aws_json', testing_mode=True)
logging.getLogger('shop').info('order placed')
```

```json
{"logger":"mh_structlog","level":"warning","timestamp":"2026-12-31T10:14:44.305Z","message":"logging was already configured, so I return and do nothing."}
{"logger":"shop","level":"info","timestamp":"2026-12-31T10:14:44.306Z","message":"order placed"}
{"logger":"shop","level":"INFO","timestamp":"2026-12-31T10:14:44.306Z","message":"order placed"}
```

### `max_frames`

The maximum number of frames to include in the stacktrace of a logged exception. When a stacktrace is longer, frames in the middle are skipped and an equal number of first and last ones is kept (so 8 of each for the default of 16).

```python
import mh_structlog as logging

logging.setup(log_format='json', max_frames=2)


def countdown(n):
    if n == 0:
        raise ValueError('liftoff')
    countdown(n - 1)


try:
    countdown(5)
except ValueError:
    logging.getLogger('rocket').exception('launch failed')
```

The output, formatted for readability and with some fields left out:

```json
{
  "logger": "rocket",
  "level": "error",
  "exception": [
    {
      "exc_type": "ValueError",
      "exc_value": "liftoff",
      "frames": [
        {"filename": "/app/main.py", "lineno": 13, "name": "<module>"},
        {"filename": "", "lineno": -1, "name": "Skipped frames: 5"},
        {"filename": "/app/main.py", "lineno": 8, "name": "countdown", "locals": {"n": "0"}}
      ]
    }
  ],
  "message": "launch failed"
}
```

The value should be at least 1, but a minimum number of frames is always shown: 2 for the json formats and 4 for `console`.

### `sentry_config`

Report logs to Sentry. This is a dict with the arguments of the [structlog-sentry](https://github.com/kiwicom/structlog-sentry?tab=readme-ov-file#usage) processor. It requires the `sentry` extra, and you should initialize the Sentry SDK yourself.

```python
import mh_structlog as logging
import sentry_sdk

sentry_sdk.init(dsn='https://<key>@<organization>.ingest.sentry.io/<project>')

logging.setup(
    log_format='json',
    sentry_config={'event_level': logging.WARNING},  # create Sentry events starting from this level
)

logger = logging.getLogger('shop')
logger.info('order placed')  # no event in Sentry
logger.warning('stock low', product='duck')  # event in Sentry, with the tag product=duck
logger.error('known problem', sentry_skip=True)  # no event in Sentry
```

All logs are still written to stdout as usual, without the `sentry_skip` field:

```json
{"logger":"shop","level":"info","timestamp":"2026-12-31T10:14:45.090Z","message":"order placed"}
{"product":"duck","logger":"shop","level":"warning","timestamp":"2026-12-31T10:14:45.091Z","message":"stock low"}
{"logger":"shop","level":"error","timestamp":"2026-12-31T10:14:45.135Z","message":"known problem"}
```

This package uses some different defaults than structlog-sentry:

- `tag_keys` is `'__all__'`, so all fields with a primitive value are added to the event as tags. Pass `None` to disable this.
- `ignore_loggers` contains the logger of the [Django access logs](#django-access-logs). If you pass your own list, add `'mh_structlog.django.access'` to it to keep ignoring that one.

Use `{'active': False}` to disable the integration, e.g. in a development environment.

### `additional_processors`

A list of extra [structlog processors](https://www.structlog.org/en/stable/processors.html), which can change the content of every log. They also apply to logs made with the standard library. This package provides a few, and you can write your own function:

- `FieldsAdder(data)` adds fixed fields.
- `FieldDropper(fields)` removes fields.
- `FieldRenamer(enable, name_from, name_to)` renames a field, if `enable` is true.

```python
import mh_structlog as logging


def uppercase_message(logger, method_name, event_dict):
    event_dict['event'] = event_dict['event'].upper()
    return event_dict


logging.setup(
    log_format='json',
    additional_processors=[
        logging.FieldsAdder({'service': 'webshop', 'env': 'production'}),
        logging.FieldDropper(['internal_id']),
        logging.FieldRenamer(True, 'user', 'user_id'),
        uppercase_message,
    ],
)

logging.getLogger('shop').info('order placed', user=7, internal_id='x1')
```

```json
{"logger":"shop","level":"info","timestamp":"2026-12-31T10:14:45.606Z","service":"webshop","env":"production","user_id":7,"message":"ORDER PLACED"}
```

The processors run in the given order. At that point the message is still in the `event` field, it is renamed to `message` afterwards.

### `timestamp_ms_precision`

Timestamps are in UTC and have millisecond precision. Set this to `False` to keep the microseconds.

```python
import mh_structlog as logging

logging.setup(log_format='json', timestamp_ms_precision=False)

logging.getLogger('shop').info('order placed')
```

```json
{"logger":"shop","level":"info","timestamp":"2026-12-31T10:14:46.053947Z","message":"order placed"}
```

With the default `True`, the timestamp would be `2026-12-31T10:14:46.053Z`.

### `dump_objects_as_dict`

Log dataclasses, Pydantic models and mappings as json objects, instead of as their string representation. This also applies to objects nested inside lists, sets and dicts.

```python
from dataclasses import dataclass

import mh_structlog as logging

logging.setup(log_format='json', dump_objects_as_dict=True)


@dataclass
class Product:
    name: str
    price: int


logging.getLogger('shop').info('order placed', product=Product('duck', 5), extras=[Product('hat', 2)])
```

```json
{"product":{"name":"duck","price":5},"extras":[{"name":"hat","price":2}],"logger":"shop","level":"info","timestamp":"2026-12-31T10:14:46.844Z","message":"order placed"}
```

With `dump_objects_as_dict=False`:

```json
{"product":"Product(name='duck', price=5)","extras":["Product(name='hat', price=2)"],"logger":"shop","level":"info","timestamp":"2026-12-31T10:14:47.647Z","message":"order placed"}
```

Sets are logged as json lists, and objects inside a tuple are not converted. It has no effect if the `log_format` is `console`.

### `trusted_proxy_count`

The number of entries at the end of the `X-Forwarded-For` header which are added by proxies you trust. It is used to determine the client IP in the [Django access logs](#django-access-logs), and has no effect on other logs.

```python
import mh_structlog as logging

logging.setup(log_format='json', trusted_proxy_count=1)
```

For a request which arrives from the address `10.0.0.5` with the header `X-Forwarded-For: 1.2.3.4, 203.0.113.9`, the logged `ip_address` is:

| `trusted_proxy_count` | `ip_address` | |
| --- | --- | --- |
| `0` (default) | `10.0.0.5` | The address of the direct connection (`REMOTE_ADDR`) |
| `1` | `203.0.113.9` | The last entry of the header |
| `2` | `1.2.3.4` | The second to last entry of the header |
| `3` | `10.0.0.5` | The header has too few entries, so `REMOTE_ADDR` is used |

Do not set the count higher than the number of entries your proxies add, or clients can spoof their IP. Some load balancers add more than one entry: Google Cloud's external Application Load Balancer adds both the client IP and its own, so it needs `2`.

### `mask_variables`

Logged exceptions include the local variables of every frame in the stacktrace. This is a list of variable names of which the value should be masked. To leave out all local variables, see [`include_local_variables`](#include_local_variables). Names are matched case-insensitively and in full, use `*` as a wildcard.

```python
import mh_structlog as logging

logging.setup(log_format='json', mask_variables=['password', '*token*'])


def login(username, password):
    api_token = 'abc123'
    raise ValueError('login failed')


try:
    login('alice', 'hunter2')
except ValueError:
    logging.getLogger('auth').exception('oops')
```

The last frame in the output, formatted for readability:

```json
{
  "filename": "/app/main.py",
  "lineno": 8,
  "name": "login",
  "locals": {
    "username": "'alice'",
    "password": "hu*****",
    "api_token": "ab****"
  }
}
```

The first 2 characters of a value stay visible and every other character is replaced by `*`, values of 1 or 2 characters are masked completely.

Only the names of local variables are matched: a sensitive value is still logged if it is inside another variable (e.g. a dict or object), in the exception message, or in the source code lines which the `console` format shows. This option does not affect what is sent to Sentry, which has its own [data scrubbing](https://docs.sentry.io/platforms/python/data-management/sensitive-data/).

### `include_local_variables`

Set this to `False` to leave the local variables out of all logged exceptions, on stdout and in the log file. [`mask_variables`](#mask_variables) then has no effect.

```python
import mh_structlog as logging

logging.setup(log_format='json', include_local_variables=False)


def login(username, password):
    raise ValueError('login failed')


try:
    login('alice', 'hunter2')
except ValueError:
    logging.getLogger('auth').exception('oops')
```

The last frame in the output, formatted for readability:

```json
{
  "filename": "/app/main.py",
  "lineno": 7,
  "name": "login"
}
```

Values can still be logged through the exception message, or the source code lines which the `console` format shows. This option does not affect what is sent to Sentry, its SDK has [its own option](https://docs.sentry.io/platforms/python/configuration/options/) for local variables.

## Usage in a Django project

Install the package with the `django` extra, and replace Django's own logging configuration by a call to `setup()` in your settings:

```python
# settings.py
from mh_structlog import CRITICAL, ERROR, INFO, WARNING, filter_named_logger, setup

# Prevent Django from applying its own logging configuration on top of ours
LOGGING_CONFIG = None

setup(
    logging_configs=[
        filter_named_logger('django.db.backends', INFO),  # DEBUG logs every SQL query (if settings.DEBUG is True)
        filter_named_logger('django.request', ERROR),  # keep unhandled exceptions, 4xx are in the access logs
        filter_named_logger('django.server', CRITICAL),  # the access logs of runserver
        filter_named_logger('django.template', INFO),
        filter_named_logger('django.utils.autoreload', INFO),
        filter_named_logger('urllib3', INFO),
        filter_named_logger('botocore', WARNING),
    ],
    max_frames=5,
)
```

With `LOGGING_CONFIG = None`, the `LOGGING` setting is not used anymore. Put your configuration in [`logging_configs`](#logging_configs) instead.

If you split your settings per environment, call `setup()` only in the shared base file: later calls are ignored. The format and level can differ per environment with the `LOG_FORMAT` and `LOG_LEVEL` environment variables. If your tests need to call `setup()` again, enable [`testing_mode`](#testing_mode) for them.

In the rest of your project, create loggers as usual:

```python
# views.py
import mh_structlog as logging
from django.http import HttpResponse

logger = logging.getLogger(__name__)


def order(request, order_id):
    logger.info('order viewed', order_id=order_id)
    return HttpResponse('ok')
```

### Django access logs

To log every request as a structured log entry, add the middleware to your Django settings:

```python
MIDDLEWARE = [
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'mh_structlog.django.StructLogAccessLoggingMiddleware',
    # ...
]
```

```json
{"latency_ms":12,"method":"GET","status":200,"referrer":"","request_user_id":null,"ip_address":"203.0.113.9","logger":"mh_structlog.django.access","level":"info","timestamp":"2026-12-31T10:14:50.003Z","message":"/orders/"}
```

Place it after `AuthenticationMiddleware`, which provides the user for `request_user_id`. Under ASGI this is required. Requests which are answered by a middleware higher in the list are not logged.

Responses with a 4xx status are logged as warnings, and those with a 5xx status as errors. All formats except `console` include the client IP as `ip_address`, and `gcp_json` also adds an `httpRequest` field with the request details. Behind proxies or load balancers, configure [`trusted_proxy_count`](#trusted_proxy_count) to log the correct client IP.

### Request context

Fields bound with `structlog.contextvars` are added to all following logs of the same request, including its access log. Clear them at the start of each request, so they do not leak into the next one:

```python
# middleware.py
from django.utils.deprecation import MiddlewareMixin
from structlog.contextvars import clear_contextvars


class ClearLogContextMiddleware(MiddlewareMixin):
    def process_request(self, request):
        clear_contextvars()
```

Add this class at the top of `MIDDLEWARE`. Then you can bind fields anywhere in your code:

```python
from structlog.contextvars import bind_contextvars

bind_contextvars(order_id=42)
```

## Development

Install the environment:

```shell
uv sync --python-preference only-managed --frozen --all-extras --all-groups
```

Run the unittests:

```shell
uv run pytest -s --pdb --pdbcls=IPython.terminal.debugger:Pdb
```

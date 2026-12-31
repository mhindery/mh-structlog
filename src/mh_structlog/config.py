from __future__ import annotations

import logging  # ruff: ignore[noqa-comments]
import logging.config
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import structlog
from structlog.processors import CallsiteParameter

from . import processors
from .tracebacks import MaskingExceptionDictTransformer, MaskingRichTracebackFormatter


if TYPE_CHECKING:
    from collections.abc import Callable


SELECTED_LOG_FORMAT = 'console'
TRUSTED_PROXY_COUNT = 0


class StructlogLoggingConfigExceptionError(Exception):
    """Exception to raise if the config is not correct."""


def setup(  # ruff: ignore[too-many-branches, too-many-statements, complex-structure]
    log_format: Literal["console", "json", "gcp_json", "aws_json"] | None = None,
    logging_configs: list[dict] | None = None,
    include_source_location: bool = False,
    global_filter_level: int | None = None,
    log_file: str | Path | None = None,
    log_file_format: Literal["console", "json"] | None = None,
    testing_mode: bool = False,
    max_frames: int = 16,
    sentry_config: dict | None = None,
    additional_processors: list | None = None,
    timestamp_ms_precision: bool | None = True,
    dump_objects_as_dict: bool | None = True,
    trusted_proxy_count: int = 0,
    mask_variables: list[str] | None = None,
    include_local_variables: bool = True,
) -> None:
    """This method configures structlog and the standard library logging module."""
    global SELECTED_LOG_FORMAT, TRUSTED_PROXY_COUNT  # ruff: ignore[global-statement]

    # Unless we are in testing mode, don't configure logging if it was already configured.
    # During testing, we need te flexibility to configure logging multiple times.
    if structlog.is_configured() and not testing_mode:
        from logging import getLogger  # ruff: ignore[import-outside-top-level]

        getLogger('mh_structlog').warning('logging was already configured, so I return and do nothing.')
        return

    shared_processors: list[Callable] = [
        structlog.stdlib.add_logger_name,  # add the logger name
        structlog.stdlib.add_log_level,  # add the log level as textual representation
        structlog.processors.TimeStamper(fmt="iso", utc=True),  # add a timestamp
        structlog.contextvars.merge_contextvars,  # add variables and bound data from global context
    ]

    if timestamp_ms_precision:
        shared_processors.append(processors.cap_timestamp_to_ms_precision)

    if additional_processors:
        shared_processors.extend(additional_processors)

    if max_frames <= 0:
        raise StructlogLoggingConfigExceptionError("max_frames should be a positive integer.")

    if trusted_proxy_count < 0:
        raise StructlogLoggingConfigExceptionError("trusted_proxy_count should be zero or a positive integer.")

    if isinstance(mask_variables, str):
        raise StructlogLoggingConfigExceptionError(
            "mask_variables should be a list of variable names/patterns, not a single string."
        )
    mask_variables = mask_variables or []

    # Configure stdout formatter
    if log_format is None:
        # Take the log format from the environment variable if it is set to a valid value, otherwise determine it based on whether we are in a terminal or not.
        if log_format_env := os.environ.get("LOG_FORMAT"):
            if log_format_env in {"console", "json", "gcp_json", "aws_json"}:
                log_format = log_format_env
            else:
                logging.getLogger('mh_structlog').warning(
                    'LOG_FORMAT environment variable is set to %s, but that is not an accepted value, so it is ignored.',
                    log_format_env,
                )
        if not log_format:
            log_format = "console" if sys.stdout.isatty() else "json"

        # Determine a more specific log format based on environment if possible.
        if log_format == "json":
            if os.environ.get("GCP_PROJECT"):
                log_format = "gcp_json"
            elif os.environ.get("AWS_REGION"):
                log_format = "aws_json"
    if log_format not in {"console", "json", "gcp_json", "aws_json"}:
        raise StructlogLoggingConfigExceptionError("Unknown logging format requested.")

    SELECTED_LOG_FORMAT = log_format
    TRUSTED_PROXY_COUNT = trusted_proxy_count

    if dump_objects_as_dict and log_format in {"json", "gcp_json", "aws_json"}:
        shared_processors.append(processors.ObjectToDictTransformer())

    if sentry_config and sentry_config.get('active', True):
        try:
            from . import sentry  # ruff: ignore[import-outside-top-level]
        except ImportError as e:
            raise StructlogLoggingConfigExceptionError(
                "sentry_config was provided, but mh_structlog.sentry could not be imported. "
                "Make sure this package is installed with its 'sentry' extra."
            ) from e
        # By default, ignore our own request access logger (which is only used when you use the Django access logger from this package in your project).
        # When a request errors, there are normally other exceptions that show up in Sentry for it; adding the
        # access log at the end only results in a duplicate event.
        #
        # When you specify ignore_loggers manually, it is not ignored anymore, so you should add it yourself (when wanted).
        sentry_config.setdefault('ignore_loggers', ['mh_structlog.django.access'])
        shared_processors.append(sentry.SentryProcessor(**sentry_config))
    else:
        # In case logging statements add sentry_skip, but Sentry isn't configured at all, we do not want to output that key.
        shared_processors.append(processors.FieldDropper(['sentry_skip']))

    if log_format == "console":
        selected_formatter = "mh_structlog_colored"
    elif log_format in {"json", "gcp_json", "aws_json"}:
        selected_formatter = "mh_structlog_json"

    if include_source_location:
        shared_processors.append(
            structlog.processors.CallsiteParameterAdder(
                parameters={CallsiteParameter.PATHNAME, CallsiteParameter.LINENO, CallsiteParameter.FUNC_NAME}
            )
        )

    wrapper_class = structlog.stdlib.BoundLogger

    env_log_level_constant = None
    if env_log_level_str := os.environ.get('LOG_LEVEL', '').upper():
        env_log_level_constant = logging._nameToLevel.get(env_log_level_str)  # ruff: ignore[private-member-access]

        if not env_log_level_constant:
            raise StructlogLoggingConfigExceptionError(
                f"LOG_LEVEL environment variable has unrecognized value: {env_log_level_str}"
            )

    if global_filter_level is not None and env_log_level_constant and env_log_level_constant != global_filter_level:
        logging.getLogger('mh_structlog').warning(
            'Both global_filter_level (%s, %s) and LOG_LEVEL environment variable (%s, %s) are set, but they differ. global_filter_level takes precedence.',
            global_filter_level,
            logging.getLevelName(global_filter_level),
            env_log_level_constant,
            logging.getLevelName(env_log_level_constant),
        )

    if global_filter_level is None and env_log_level_constant is not None:
        global_filter_level = env_log_level_constant

    if global_filter_level is not None:
        if global_filter_level not in logging._nameToLevel.values():  # ruff: ignore[private-member-access]
            raise StructlogLoggingConfigExceptionError(
                f"global_filter_level has unrecognized value: {global_filter_level}"
            )
        wrapper_class = structlog.make_filtering_bound_logger(global_filter_level)

    # Structlog configuration
    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.filter_by_level,  # filter based on the stdlib logging config
            structlog.stdlib.PositionalArgumentsFormatter(),  # Allow string formatting with positional arguments in log calls
            structlog.processors.StackInfoRenderer(
                additional_ignores=['mh_structlog']
            ),  # when you create a log and specify stack_info=True, add a stacktrace to the log
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=wrapper_class,
        cache_logger_on_first_use=not testing_mode,  # https://www.structlog.org/en/stable/testing.html#testing
    )

    # Std lib logging configuration.
    stdlib_logging_config = {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "mh_structlog_plain": {
                "()": structlog.stdlib.ProcessorFormatter,
                "processors": [
                    processors.add_flattened_extra,  # extract the content of 'extra' and add it as entries in the event dict
                    structlog.stdlib.ProcessorFormatter.remove_processors_meta,  # remove some fields used by structlogs internal logic
                    structlog.processors.EventRenamer("message"),
                    structlog.dev.ConsoleRenderer(
                        colors=False,
                        force_colors=False,
                        pad_event_to=80,
                        sort_keys=True,
                        event_key="message",
                        exception_formatter=MaskingRichTracebackFormatter(
                            width=None,
                            max_frames=max_frames,
                            show_locals=include_local_variables,
                            locals_hide_dunder=True,
                            mask_variables=mask_variables,
                        ),
                    ),
                ],
                "foreign_pre_chain": shared_processors,
            },
            "mh_structlog_colored": {
                "()": structlog.stdlib.ProcessorFormatter,
                "processors": [
                    processors.add_flattened_extra,  # extract the content of 'extra' and add it as entries in the event dict
                    structlog.stdlib.ProcessorFormatter.remove_processors_meta,  # remove some fields used by structlogs internal logic
                    structlog.processors.EventRenamer("message"),
                    structlog.dev.ConsoleRenderer(
                        colors=True,
                        pad_event_to=80,
                        sort_keys=True,
                        event_key="message",
                        exception_formatter=MaskingRichTracebackFormatter(
                            width=None,
                            max_frames=max_frames,
                            show_locals=include_local_variables,
                            locals_hide_dunder=True,
                            mask_variables=mask_variables,
                        ),
                    ),
                ],
                "foreign_pre_chain": shared_processors,
            },
            "mh_structlog_json": {
                "()": structlog.stdlib.ProcessorFormatter,
                "processors": [
                    # Render exceptions here instead of in the shared processors, because stdout and the log file can
                    # have a different format, and the console formatters need the original exception.
                    structlog.processors.ExceptionRenderer(
                        MaskingExceptionDictTransformer(
                            show_locals=include_local_variables,
                            max_frames=max(2, max_frames),  # structlog does not support less than 2
                            mask_variables=mask_variables,
                        )
                    ),
                    processors.add_flattened_extra,  # extract the content of 'extra' and add it as entries in the event dict
                    structlog.stdlib.ProcessorFormatter.remove_processors_meta,  # remove some fields used by structlogs internal logic
                    structlog.processors.EventRenamer("message"),
                    processors.FieldRenamer(
                        log_format == 'gcp_json', 'level', 'severity'
                    ),  # rename the level field for GCP
                    processors.FieldTransformer(log_format == 'aws_json', 'level', lambda v: v.upper()),
                    processors.render_fastsimdjson,
                ],
                "foreign_pre_chain": shared_processors,
            },
        },
        "filters": {},
        "handlers": {
            "mh_structlog_stdout": {
                "level": "DEBUG" if global_filter_level is None else logging.getLevelName(global_filter_level),
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stdout",
                "formatter": selected_formatter,
            }
        },
        "loggers": {
            "": {
                "handlers": ["mh_structlog_stdout"],
                "level": "DEBUG" if global_filter_level is None else logging.getLevelName(global_filter_level),
                "propagate": True,
            },
            "stdout": {
                "handlers": ["mh_structlog_stdout"],
                "level": "DEBUG" if global_filter_level is None else logging.getLevelName(global_filter_level),
                "propagate": False,
            },
        },
    }

    # Add a handler to output to a file
    if log_file:
        # Select formatter
        if log_file_format is None:
            log_file_format = "console" if sys.stdout.isatty() else "json"
        if log_file_format not in {"console", "json"}:
            raise StructlogLoggingConfigExceptionError("Unknown logging format requested.")

        if log_file_format == "console":
            selected_file_formatter = "mh_structlog_plain"
        elif log_file_format == "json":
            selected_file_formatter = "mh_structlog_json"

        log_file = Path(log_file)
        log_file.parent.mkdir(parents=True, exist_ok=True)

        # Add a handler with file output to the root logger
        stdlib_logging_config['handlers']['mh_structlog_file'] = {
            "level": "DEBUG" if global_filter_level is None else logging.getLevelName(global_filter_level),
            "class": "logging.FileHandler",
            "formatter": selected_file_formatter,
            'filename': str(log_file.resolve()),
        }
        stdlib_logging_config['loggers']['']['handlers'].append('mh_structlog_file')
        # Add a named logger to log to the file only (the root logger logs to both stdout and file)
        stdlib_logging_config['loggers']['file'] = {
            "handlers": ["mh_structlog_file"],
            "level": "DEBUG" if global_filter_level is None else logging.getLevelName(global_filter_level),
            "propagate": False,
        }

    # Merge in additional logging configs that were passed in by the caller.
    if logging_configs:
        for lc in logging_configs:
            for k, v in lc.get("loggers", {}).items():
                if k in {"", "root"}:
                    raise StructlogLoggingConfigExceptionError(
                        "It is not allowed to specify a custom root logger, since structlog configures that one."
                    )
                # Add our handler if none was specified explicitly
                if "handlers" not in v:
                    v["handlers"] = ["mh_structlog_stdout"]
                    if log_file:
                        v['handlers'].append('mh_structlog_file')
                if "level" not in v:
                    v["level"] = "DEBUG" if global_filter_level is None else logging.getLevelName(global_filter_level)
                    v["propagate"] = False
                stdlib_logging_config["loggers"][k] = v
            for k, v in lc.get("handlers", {}).items():
                # Set the formatter to ours if none was specified explicitly
                if "formatter" not in v:
                    # If we are logging to a file and we do not do json format, use the non-colored formatter
                    if "file" in v["class"].lower() and selected_formatter == "mh_structlog_colored":
                        v["formatter"] = "mh_structlog_plain"
                    else:
                        v["formatter"] = selected_formatter
                stdlib_logging_config["handlers"][k] = v
            for k, v in lc.get("formatters", {}).items():
                if k in {"mh_structlog_plain", "mh_structlog_colored", "mh_structlog_json"}:
                    raise StructlogLoggingConfigExceptionError(
                        f"It is not allowed to specify a formatter with the name {k}, since structlog configures that one."
                    )
                stdlib_logging_config["formatters"][k] = v
            for k, v in lc.get("filters", {}).items():
                stdlib_logging_config["filters"][k] = v

    logging.config.dictConfig(stdlib_logging_config)


def filter_named_logger(logger_name: str, level: int) -> dict:
    """Return a dict containing a configuration for a named logger with a certain level filter.

    Use this to silence a named logger by passing this config to the setup() method.
    """
    # fmt: off
    return {
        "loggers": {
            logger_name: {
                "level": level,
                "propagate": False,
            },
        }
    }
    # fmt: on

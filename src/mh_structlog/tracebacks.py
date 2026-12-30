"""Traceback formatters which can mask the values of sensitive local variables."""

from __future__ import annotations

import ast
import contextlib
import re
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING, Any, TextIO

from rich.console import Console
from rich.pretty import Node
from rich.traceback import Trace, Traceback
from structlog.dev import RichTracebackFormatter
from structlog.tracebacks import ExceptionDictTransformer


if TYPE_CHECKING:
    from collections.abc import Sequence

    from structlog.typing import ExcInfo


VISIBLE_CHARACTERS = 2

# The repr of a string or bytes object, followed by the number of truncated characters (if any).
_QUOTED_REPR = re.compile(r"""(b?(['"]).*\2)(?:\+\d+)?""", re.DOTALL)


def is_masked(name: str, patterns: Sequence[str]) -> bool:
    """Whether a variable name matches any of the (case-insensitive, glob-style) patterns."""
    return any(fnmatchcase(name.lower(), pattern.lower()) for pattern in patterns)


def mask_value(value_repr: str) -> str:
    """Keep the first characters of a value and replace all others by '*'. Values without any other characters are masked completely.

    Tracebacks only contain the repr of a value. For strings and bytes, the quotes around it are not part of the value.
    """
    value = value_repr
    if match := _QUOTED_REPR.fullmatch(value_repr):
        # Ignore errors and other types, a custom repr may only look like a string.
        with contextlib.suppress(SyntaxError, ValueError):
            literal = ast.literal_eval(match[1])
            if isinstance(literal, bytes):
                value = literal.decode('latin-1')  # maps every byte to one character
            elif isinstance(literal, str):
                value = literal
    if len(value) <= VISIBLE_CHARACTERS:
        return '*' * len(value)
    return value[:VISIBLE_CHARACTERS] + '*' * len(value[VISIBLE_CHARACTERS:])


class MaskingExceptionDictTransformer(ExceptionDictTransformer):
    """Transform exceptions to dicts for json output, masking the values of sensitive local variables."""

    def __init__(self, mask_variables: Sequence[str] = (), **kwargs):
        """Set the patterns of variable names to mask, other arguments are passed to the parent class."""
        super().__init__(**kwargs)
        self.mask_variables = tuple(mask_variables)

    def __call__(self, exc_info: ExcInfo) -> list[dict[str, Any]]:
        """Transform the exception, and mask the local variables in every frame."""
        stacks = super().__call__(exc_info)
        if self.mask_variables:
            self._mask(stacks)
        return stacks

    def _mask(self, stacks: list[dict[str, Any]]) -> None:
        for stack in stacks:
            for frame in stack['frames']:
                frame_locals = frame.get('locals') or {}
                for name, value_repr in frame_locals.items():
                    if is_masked(name, self.mask_variables):
                        frame_locals[name] = mask_value(value_repr)
            for nested_stacks in stack['exceptions']:  # exception groups
                self._mask(nested_stacks)


@dataclass
class MaskingRichTracebackFormatter(RichTracebackFormatter):
    """Pretty-print exceptions for console output, masking the values of sensitive local variables."""

    mask_variables: Sequence[str] = ()

    def __call__(self, sio: TextIO, exc_info: ExcInfo) -> None:
        """Print the exception, and mask the local variables in every frame."""
        if not self.mask_variables:
            super().__call__(sio, exc_info)
            return

        # The parent class has no hook between extracting and printing the traceback, so this mirrors its implementation.
        traceback = Traceback.from_exception(
            *exc_info,
            show_locals=self.show_locals,
            max_frames=self.max_frames,
            theme=self.theme,
            word_wrap=self.word_wrap,
            extra_lines=self.extra_lines,
            width=self.width,
            code_width=self.code_width,
            indent_guides=self.indent_guides,
            locals_max_length=self.locals_max_length,
            locals_max_string=self.locals_max_string,
            locals_hide_dunder=self.locals_hide_dunder,
            locals_hide_sunder=self.locals_hide_sunder,
            suppress=self.suppress,
        )
        self._mask(traceback.trace)

        sio.write("\n")
        Console(file=sio, color_system=self.color_system, width=self.width).print(traceback)

    def _mask(self, trace: Trace) -> None:
        for stack in trace.stacks:
            for frame in stack.frames:
                frame_locals = frame.locals or {}
                for name, node in frame_locals.items():
                    if is_masked(name, self.mask_variables):
                        frame_locals[name] = Node(value_repr=mask_value(node.render()))
            for nested_trace in stack.exceptions:  # exception groups
                self._mask(nested_trace)

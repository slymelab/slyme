# Copyright 2026 The SlymeLab Team
# SPDX-License-Identifier: MIT

"""Warning utilities with deduplication."""

from __future__ import annotations

import warnings
from functools import cache
from typing import Any

__all__ = ["warning_once"]


def warning_once(
    message: str | Warning,
    category: Any = None,
    stacklevel: int = 1,
    source: Any | None = None,
) -> None:
    _warning_once(message, category, stacklevel, source)


@cache
def _warning_once(
    message: str | Warning,
    category: Any = None,
    stacklevel: int = 1,
    source: Any | None = None,
) -> None:
    """Issue a warning at most once per ``(message, category, stacklevel, source)`` per session.

    Signature mirrors :func:`warnings.warn`.  One extra frame is added internally
    to account for this function.
    """
    if category is None and not isinstance(message, Warning):
        category = UserWarning
    warnings.warn(message, category=category, stacklevel=stacklevel + 1, source=source)


warning_once.cache_clear = _warning_once.cache_clear  # type: ignore[attr-defined]

# Copyright 2026 The SlymeLab Team
# SPDX-License-Identifier: MIT

from __future__ import annotations

from collections.abc import Generator, Iterable
from typing import Any

from slyme.context import Context
from slyme.execution import continuation

from .core import Node, node

__all__ = ["sequential_exec", "sequential"]


@continuation
def sequential_exec(ctx: Context, nodes: Iterable[Node]) -> Generator[Any, Any, None]:
    """Execute nodes in order."""
    for item in nodes:
        yield item.__call__.flat_call(ctx)


sequential = node(sequential_exec, inject_ctx=True)

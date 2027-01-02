# Copyright 2026 The SlymeLab Team
# SPDX-License-Identifier: MIT

"""Tree rules for the explicit structure of Nodes and Auto bindings."""

from __future__ import annotations

from slyme.inspection.common import attributes
from slyme.tree import TreeRules

from .core import Auto, Node

NODE_INSPECTION_TREE_RULES = TreeRules(
    {
        Node: attributes(
            "func",
            "params",
            "metadata",
            "inject_ctx",
            "result_to",
            type_name="slyme.node",
        ),
        Auto: attributes("value", type_name="slyme.auto"),
    }
)

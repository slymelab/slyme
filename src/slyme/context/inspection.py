# Copyright 2026 The SlymeLab Team
# SPDX-License-Identifier: MIT

"""Tree rules for Context ownership, scope and declarations."""

from __future__ import annotations

from slyme.inspection.common import attributes
from slyme.tree import TreeRules

from .compose import ScopedCompose, SharedCompose
from .core import Context, ContextView
from .scope import Identity, Scope, ScopeBinding
from .store import ContainerConfig, Declaration, EntryDef, LeafConfig

CONTEXT_INSPECTION_TREE_RULES = TreeRules(
    {
        ScopedCompose: attributes(type_name="slyme.scoped_compose"),
        SharedCompose: attributes(type_name="slyme.shared_compose"),
        Context: attributes(
            "dispose_mode", "children", "scope", "entry_defs", type_name="slyme.context"
        ),
        ContextView: attributes("path", type_name="slyme.context_view"),
        Scope: attributes("label", "parent", type_name="slyme.scope"),
        Identity: attributes("label", "blocked", type_name="slyme.identity"),
        ScopeBinding: attributes(
            "identities", "blocked", type_name="slyme.scope_binding"
        ),
        EntryDef: attributes("config", "metadata", type_name="slyme.entry_def"),
        Declaration: attributes("config", "metadata", type_name="slyme.declaration"),
        LeafConfig: attributes("mode", "scoped", type_name="slyme.leaf_config"),
        ContainerConfig: attributes(type_name="slyme.container_config"),
    }
)

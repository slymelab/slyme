# Copyright 2026 The SlymeLab Team
# SPDX-License-Identifier: MIT

"""
slyme tree utility module.
"""

from __future__ import annotations

from .core import (
    AttributeKey,
    FlattenFunc,
    KeyPath,
    MappingKey,
    SequenceKey,
    TraverseAux,
    TreeAux,
    TreeDef,
    TreeHandler,
    TreeKey,
    TreeResolver,
    TreeRules,
    UnflattenFunc,
    codify_key_path,
    flatten,
    flatten_one,
    flatten_with_key_path,
    get_element,
    iter,
    iter_with_key_path,
    map,
)

__all__ = [
    "KeyPath",
    "TreeKey",
    "SequenceKey",
    "MappingKey",
    "AttributeKey",
    "TreeAux",
    "TreeDef",
    "TraverseAux",
    "TreeHandler",
    "TreeRules",
    "TreeResolver",
    "FlattenFunc",
    "UnflattenFunc",
    "flatten",
    "flatten_one",
    "flatten_with_key_path",
    "iter",
    "iter_with_key_path",
    "map",
    "get_element",
    "codify_key_path",
]

# Copyright 2026 The SlymeLab Team
# SPDX-License-Identifier: MIT

"""Inspection-only descriptions for scalar values, containers and Tree keys."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from slyme.tree import (
    AttributeKey,
    FlattenFunc,
    MappingKey,
    SequenceKey,
    TreeAux,
    TreeHandler,
    TreeRules,
)
from slyme.tree.common import flatten_dict, flatten_mapping_proxy, flatten_sequence


def attributes(*names: str, type_name: str) -> TreeHandler:
    """Describe a type by its explicit fields, without reading other attributes."""
    aux = TreeAux(
        metadata={"type_name": type_name},
        children_keys=tuple(AttributeKey(name) for name in names),
    )
    if not names:
        return TreeHandler(lambda _: ((), aux), None)
    return TreeHandler(lambda obj: ((getattr(obj, name) for name in names), aux), None)


def _scalar(type_name: str) -> TreeHandler:
    aux = TreeAux(metadata={"type_name": type_name, "include_value": True})
    return TreeHandler(lambda _: ((), aux), None)


def _container(type_name: str, flatten: FlattenFunc) -> TreeHandler:
    def describe(obj: object) -> tuple[Iterable[Any], TreeAux]:
        children, aux = flatten(obj)
        return children, replace(aux, metadata={**aux.metadata, "type_name": type_name})

    return TreeHandler(describe, None)


def _key(type_name: str, field: str) -> TreeHandler:
    # Use a position here, not another TreeKey describing the key itself.
    aux = TreeAux(metadata={"type_name": type_name})
    return TreeHandler(lambda key: ((getattr(key, field),), aux), None)


COMMON_INSPECTION_TREE_RULES = TreeRules(
    {
        type(None): _scalar("null"),
        bool: _scalar("boolean"),
        int: _scalar("integer"),
        float: _scalar("float"),
        str: _scalar("string"),
        list: _container("list", flatten_sequence),
        tuple: _container("tuple", flatten_sequence),
        dict: _container("dict", flatten_dict),
        MappingProxyType: _container("mapping_proxy", flatten_mapping_proxy),
        AttributeKey: _key("slyme.tree.attribute_key", "name"),
        MappingKey: _key("slyme.tree.mapping_key", "key"),
        SequenceKey: _key("slyme.tree.sequence_key", "index"),
    }
)

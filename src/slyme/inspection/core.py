# Copyright 2026 The SlymeLab Team
# SPDX-License-Identifier: MIT

"""Expand Tree structure once per object identity, including shared and cyclic inputs."""

from __future__ import annotations

from typing import Literal

from typing_extensions import NotRequired, TypedDict

from slyme.tree import TreeResolver, TreeRules, flatten_one
from slyme.utils.exception import enrich_exception


class InspectionChild(TypedDict):
    """Indices of a child key and value in the object table."""

    key: int
    value: int


class InspectionObject(TypedDict):
    """A leaf has no children field; an empty container has an empty list."""

    type: NotRequired[str]
    value: NotRequired[object]
    children: NotRequired[list[InspectionChild]]
    truncated: NotRequired[Literal["budget", "max_depth"]]


class InspectionGraph(TypedDict):
    root: int
    objects: list[InspectionObject]


def inspect(
    value: object,
    *,
    rules: TreeRules,
    resolver: TreeResolver | None = None,
    budget: int | None = None,
    max_depth: int | None = None,
) -> InspectionGraph:
    """Expand structure breadth-first using only flatten_one.

    Handlers may provide a semantic type_name and opt into retaining the
    original object with include_value in TreeAux.metadata. Leaves without
    handlers remain opaque.

    Objects and child edges each cost one budget unit. The root is at depth
    zero. Keys and values are both children. Shared objects have no unique
    path, so resolvers must not require traversal context.
    """
    if resolver is not None and resolver.takes_aux:
        raise ValueError("Inspection requires a resolver with takes_aux=False.")
    if budget is not None and budget < 1:
        raise ValueError("Inspection budget must be positive.")
    if max_depth is not None and max_depth < 0:
        raise ValueError("Inspection max_depth must be nonnegative.")

    indices: dict[int, int] = {}
    objects: list[InspectionObject] = []
    # The work list keeps even temporary handler results alive until traversal
    # ends, so their IDs cannot be reused for unrelated objects.
    work: list[tuple[object, int]] = []

    def add(obj: object, depth: int) -> int:
        identity = id(obj)
        if identity not in indices:
            indices[identity] = len(objects)
            objects.append({})
            work.append((obj, depth))
        return indices[identity]

    root = add(value, 0)
    edges = 0
    for index, (obj, depth) in enumerate(work):
        record = objects[index]
        try:
            result = flatten_one(obj, rules=rules, resolver=resolver)
            if result is None:
                continue
            _, children, aux = result
            if "type_name" in aux.metadata:
                type_name = aux.metadata["type_name"]
                if not isinstance(type_name, str):
                    raise TypeError("Inspection type_name must be a string.")
                record["type"] = type_name
            include_value = aux.metadata.get("include_value", False)
            if not isinstance(include_value, bool):
                raise TypeError("Inspection include_value must be a boolean.")
            if include_value:
                record["value"] = obj
            record["children"] = []
            for position, child in enumerate(children):
                if max_depth is not None and depth >= max_depth:
                    record["truncated"] = "max_depth"
                    break
                key = (
                    position
                    if aux.children_keys is None
                    else aux.children_keys[position]
                )
                if budget is not None:
                    # Admit the whole edge or none of it, including new targets.
                    fresh = {id(x) for x in (key, child) if id(x) not in indices}
                    if len(objects) + edges + 1 + len(fresh) > budget:
                        record["truncated"] = "budget"
                        break
                record["children"].append(
                    {"key": add(key, depth + 1), "value": add(child, depth + 1)}
                )
                edges += 1
        except Exception as error:
            enrich_exception(error, f"Inspection: object {index}, depth {depth}.")
            raise
    return {"root": root, "objects": objects}

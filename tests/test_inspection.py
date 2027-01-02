from __future__ import annotations

import gc
import json
import weakref
from types import MappingProxyType

import pytest

from slyme.context import Context, ScopedCompose, SharedCompose, leaf
from slyme.inspection import inspect
from slyme.inspection.common import COMMON_INSPECTION_TREE_RULES
from slyme.node import auto, node
from slyme.tree import (
    AttributeKey,
    TreeAux,
    TreeHandler,
    TreeKey,
    TreeResolver,
    TreeRules,
)
from slyme.tree.common import DATA_RULES


def fields(objects, index):
    """Read fields whose keys have the standard single-child description."""
    return {
        objects[objects[edge["key"]]["children"][0]["value"]]["value"]: edge["value"]
        for edge in objects[index]["children"]
    }


def test_only_static_bindings_are_expanded(monkeypatch):
    ctx = Context()
    try:
        ctx.declare({"input": leaf(), "out": leaf()})
        ctx.set("input", "secret")
        rules = ctx.get("$.inspection.tree_rules").resolve(ctx.scope)

        def forbidden(*args, **kwargs):
            pytest.fail("inspection must not execute the graph or look up a value")

        task = node(forbidden)
        nested = task.auto_partial(source="input")
        graph = task.partial(x=auto([nested, nested]), text="literal").to("out")
        provider = ScopedCompose(factory=forbidden, query=forbidden)
        shared = SharedCompose(factory=forbidden, query=forbidden)
        with monkeypatch.context() as patch:
            for cls, method in (
                (Context, "get"),
                (Context, "flatten"),
                (ScopedCompose, "resolve"),
                (ScopedCompose, "layers"),
                (ScopedCompose, "layer"),
                (SharedCompose, "resolve"),
            ):
                patch.setattr(cls, method, forbidden)
            result = inspect([graph, ctx, provider, shared], rules=rules)
        wire = json.dumps(result, allow_nan=False)
        assert "secret" not in wire
        objects = json.loads(wire)["objects"]
        top = fields(objects, result["root"])
        assert objects[top[0]]["type"] == "slyme.node"
        assert objects[top[1]]["type"] == "slyme.context"
        assert {obj.get("type") for obj in objects} >= {
            "slyme.tree.attribute_key",
            "slyme.tree.sequence_key",
            "slyme.tree.mapping_key",
            "slyme.scope",
            "slyme.entry_def",
            "slyme.leaf_config",
            "slyme.container_config",
        }
        params = fields(objects, top[0])
        assert set(params) == {"func", "params", "metadata", "inject_ctx", "result_to"}
        assert objects[params["result_to"]]["value"] == "out"
        args = fields(objects, params["params"])
        assert objects[args["text"]]["value"] == "literal"
        children = fields(objects, fields(objects, args["x"])["value"])
        assert children[0] == children[1]
        sources = fields(objects, fields(objects, children[0])["params"])
        assert objects[fields(objects, sources["source"])["value"]]["value"] == "input"
        snapshot = fields(objects, top[1])["entry_defs"]
        assert objects[snapshot]["type"] == "mapping_proxy"
        entries = fields(objects, snapshot)
        assert list(entries) == list(ctx.entry_defs)
        for definition in entries.values():
            assert objects[definition]["type"] == "slyme.entry_def"
            assert set(fields(objects, definition)) == {"config", "metadata"}
        assert objects[top[2]] == {"type": "slyme.scoped_compose", "children": []}
        assert objects[top[3]] == {"type": "slyme.shared_compose", "children": []}
        ctx.set("input", "changed")
        assert inspect([graph, ctx, provider, shared], rules=rules) == result
        assert not ctx.exists("out")
    finally:
        ctx.dispose()


def test_view_exposes_only_its_prefix_and_never_reads_the_context():
    ctx = Context()
    ctx.declare({"group": {"field": leaf()}})
    ctx.set("group.field", 42)
    view = ctx.get("group")
    rules = ctx.get("$.inspection.tree_rules").resolve(ctx.scope)
    ctx.dispose()
    graph = inspect(view, rules=rules)
    objects = graph["objects"]
    path = fields(objects, graph["root"])
    assert objects[graph["root"]]["type"] == "slyme.context_view"
    assert list(path) == ["path"]
    assert objects[path["path"]]["value"] == "group"


def test_opaque_objects_are_neither_probed_nor_retained():
    class Opaque:
        __hash__ = None

        def fail(self, *args):
            pytest.fail("unexpected object protocol")

        __eq__ = __getattr__ = __iter__ = __repr__ = __await__ = fail

    x = Opaque()
    ptr = weakref.ref(x)
    graph = inspect([x, x, Opaque()], rules=DATA_RULES)
    first, second, third = graph["objects"][0]["children"]
    assert first["value"] == second["value"] != third["value"]
    assert graph["objects"][first["value"]] == {}
    del x
    gc.collect()
    assert ptr() is None


@pytest.mark.parametrize(
    ("value", "name"),
    [
        (False, "boolean"),
        (0, "integer"),
        (1.5, "float"),
        ("", "string"),
        (None, "null"),
    ],
)
def test_scalar_values_require_explicit_metadata(value, name):
    assert inspect(value, rules=TreeRules())["objects"] == [{}]
    assert inspect(value, rules=DATA_RULES)["objects"] == [{}]
    graph = inspect(value, rules=COMMON_INSPECTION_TREE_RULES)
    assert graph["objects"] == [{"type": name, "value": value, "children": []}]
    assert graph["objects"][0]["value"] is value
    rules = TreeRules({type(value): TreeHandler(lambda _: ((), TreeAux()), None)})
    assert inspect(value, rules=rules)["objects"] == [{"children": []}]


@pytest.mark.parametrize(
    ("container", "name"),
    [
        ([], "list"),
        ((), "tuple"),
        ({}, "dict"),
        (MappingProxyType({}), "mapping_proxy"),
    ],
)
def test_containers_expose_semantic_names_without_retaining_values(container, name):
    assert inspect(container, rules=COMMON_INSPECTION_TREE_RULES)["objects"] == [
        {"type": name, "children": []}
    ]


def test_custom_rules_control_type_and_value_independently():
    data = b"payload"
    assert inspect(data, rules=COMMON_INSPECTION_TREE_RULES)["objects"] == [{}]
    aux = TreeAux(metadata={"include_value": True, "private": "not serialized"})
    rules = TreeRules({bytes: TreeHandler(lambda _: ((), aux), None)})
    record = inspect(data, rules=rules)["objects"][0]
    assert record == {"value": data, "children": []}
    assert record["value"] is data

    redacted = TreeHandler(
        lambda _: (
            (),
            TreeAux(metadata={"type_name": "example.blob", "include_value": False}),
        ),
        None,
    )
    graph = inspect(data, rules=rules, resolver=TreeResolver(lambda _: redacted))
    assert graph["objects"] == [{"type": "example.blob", "children": []}]


def test_metadata_follows_the_selected_handler_for_each_object():
    def describe(value):
        return value, TreeAux(
            metadata={
                "type_name": "example.items" if value else "example.empty",
                "include_value": bool(value),
            }
        )

    shared = [1]
    graph = inspect(
        [shared, [], shared], rules=TreeRules({list: TreeHandler(describe, None)})
    )
    records = graph["objects"]
    first, second, third = records[0]["children"]
    assert first["value"] == third["value"]
    assert records[first["value"]]["value"] is shared
    assert records[first["value"]]["type"] == "example.items"
    assert records[second["value"]] == {"type": "example.empty", "children": []}


@pytest.mark.parametrize(
    ("key", "value"), [("include_value", "false"), ("type_name", 1)]
)
def test_invalid_inspection_metadata_is_rejected(key, value):
    rules = TreeRules(
        {str: TreeHandler(lambda _: ((), TreeAux(metadata={key: value})), None)}
    )
    with pytest.raises(TypeError, match=key):
        inspect("secret", rules=rules)


def test_tree_dispatch_and_custom_keys_need_no_getters_or_reconstruction():
    class Key(TreeKey):
        pass

    class Subclass(str):
        pass

    key = Key()
    handler = TreeHandler(
        lambda obj: ((key,), TreeAux(children_keys=(key,))),
        lambda *_: pytest.fail("unflatten"),
    )
    rules = TreeRules({str: handler})
    value = Subclass("not a scalar")
    assert inspect(value, rules=rules)["objects"][0] == {}
    resolver = TreeResolver(lambda obj: handler if obj is value else False)
    graph = inspect(value, rules=rules, resolver=resolver)
    assert graph["objects"][0]["children"] == [{"key": 1, "value": 1}]
    assert len(graph["objects"]) == 2
    leaf = inspect("input", rules=rules, resolver=TreeResolver(lambda _: True))
    assert "children" not in leaf["objects"][0]


def test_keys_expand_using_the_same_rules_as_values():
    key = AttributeKey("name")
    rules = TreeRules(
        {
            tuple: TreeHandler(
                lambda pair: (pair, TreeAux(children_keys=(key,))), None
            ),
            AttributeKey: TreeHandler(lambda k: ((k.name,), TreeAux()), None),
        }
    )
    rules = TreeRules.merge((rules, COMMON_INSPECTION_TREE_RULES))
    objects = inspect((key,), rules=rules)["objects"]
    assert objects[0]["children"] == [{"key": 1, "value": 1}]
    assert objects[objects[1]["children"][0]["value"]]["value"] == "name"


@pytest.mark.parametrize("stage", ["resolver", "handler", "iterator"])
def test_error_preserves_original_exception_and_identifies_source(stage):
    class Failure(Exception):
        def __str__(self):
            pytest.fail("do not stringify exceptions")

    error = Failure()
    cause = ValueError()

    def check(point):
        if stage == point:
            raise error from cause

    def resolve(value):
        check("resolver")
        return False

    def flatten(value):
        check("handler")

        def items():
            check("iterator")
            yield 1

        return items(), TreeAux()

    with pytest.raises(Failure) as caught:
        inspect(
            [],
            rules=TreeRules({list: TreeHandler(flatten, None)}),
            resolver=TreeResolver(resolve),
        )
    assert caught.value is error and error.__cause__ is cause
    assert any(
        "Inspection: object 0" in note
        for note in getattr(error, "__notes__", error.args)
    )

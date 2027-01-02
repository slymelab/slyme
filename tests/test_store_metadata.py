from __future__ import annotations

import gc
import weakref
from dataclasses import FrozenInstanceError, dataclass
from itertools import permutations

import pytest

from slyme.context import (
    ContainerConfig,
    Context,
    Declaration,
    EntryDef,
    LeafConfig,
    Metadata,
    container,
    leaf,
)
from slyme.context.store import _Store


@dataclass(frozen=True)
class Description(Metadata):
    text: str


@dataclass(frozen=True)
class EquivalentDescription(Metadata):
    text: str

    def equals(self, other: Metadata) -> bool:
        return type(other) is EquivalentDescription and self.text == other.text


def test_identity_default_is_independent_of_dataclass_equality() -> None:
    first, equivalent = Description("one"), Description("one")
    assert first == equivalent
    assert first.equals(first)
    assert not first.equals(equivalent)
    store = _Store()
    store.declare({"value": leaf(metadata={"docs": first})})
    cached = store.entry_def("value").config
    duplicate = store.declare({"value": leaf(metadata={"docs": first})})
    assert store.entry_def("value").config is cached
    duplicate()
    assert store.entry_def("value").config is cached
    with pytest.raises(ValueError, match="Conflicting metadata.*docs") as caught:
        store.declare({"value": leaf(metadata={"docs": equivalent})})
    caught.match("Context path 'value'")
    with pytest.raises(FrozenInstanceError):
        first.text = "other"


@pytest.mark.parametrize("factory", [leaf, container])
def test_metadata_mapping_is_a_read_only_snapshot(factory) -> None:
    item = Description("one")
    items = {"docs": item}
    config = factory(metadata=items)
    items["docs"] = Description("two")
    assert config.metadata["docs"] is item
    with pytest.raises(TypeError):
        config.metadata["other"] = item


def test_identity_shortcut_never_calls_equality() -> None:
    class NoComparison(Metadata):
        def equals(self, other: Metadata) -> bool:
            raise AssertionError("Identical markers need no comparison")

        def __eq__(self, other: object) -> bool:
            raise AssertionError("Python equality is not the protocol")

    marker = NoComparison()
    store = _Store()
    first = store.declare({"value": leaf(metadata={"key": marker})})
    second = store.declare({"value": leaf(metadata={"key": marker})})
    view = store.entry_def("value").metadata
    first()
    assert store.entry_def("value").metadata is view
    assert view["key"] is marker
    second()


@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_equivalent_originals_follow_remaining_declaration_order(order) -> None:
    store = _Store()
    markers = [EquivalentDescription("one") for _ in range(3)]
    removes = [store.declare({"value": leaf(metadata={"docs": m})}) for m in markers]
    entry = store.entry_def("value")
    snapshot = entry.metadata
    configs = [d.config for d in entry._declarations.values()]
    active = list(range(3))
    for index in order:
        removes[index]()
        active.remove(index)
        assert snapshot["docs"] is markers[0]
        if active:
            assert entry.metadata["docs"] is markers[active[0]]
            assert entry.config is configs[active[0]]
        else:
            assert not entry.alive
            assert not entry._metadata_declarations
            assert snapshot["docs"] is markers[0]
            with pytest.raises(LookupError):
                _ = entry.metadata
            with pytest.raises(LookupError):
                _ = entry.config


def test_only_incoming_distinct_objects_are_compared(monkeypatch) -> None:
    calls = []
    original = EquivalentDescription.equals

    def equals(self, other):
        calls.append((self, other))
        return original(self, other)

    monkeypatch.setattr(EquivalentDescription, "equals", equals)
    a, b, c = [EquivalentDescription("one") for _ in range(3)]
    store = _Store()
    remove_a = store.declare({"value": leaf(metadata={"docs": a})})
    remove_b = store.declare({"value": leaf(metadata={"docs": b})})
    remove_c = store.declare({"value": leaf(metadata={"docs": c})})
    assert len(calls) == 2
    assert calls[0][0] is a and calls[0][1] is b
    assert calls[1][0] is a and calls[1][1] is c
    entry = store.entry_def("value")
    old = entry.metadata
    remove_a()
    assert entry.metadata["docs"] is b
    assert old["docs"] is a
    cached = entry.metadata
    remove_c()
    assert entry.metadata is cached
    assert len(calls) == 2
    remove_b()
    assert len(calls) == 2


@pytest.mark.parametrize(
    "first, incoming",
    [
        (leaf(), container()),
        (container(), leaf()),
        (leaf(), leaf(mode="register")),
        (leaf(mode="register"), leaf()),
    ],
)
def test_structural_conflicts_precede_metadata_comparison(first, incoming) -> None:
    class NoComparison(Metadata):
        def equals(self, other: Metadata) -> bool:
            raise AssertionError("Structural conflicts must fail first")

    def annotate(declaration: Declaration) -> Declaration:
        return Declaration(declaration.config, metadata={"key": NoComparison()})

    entry = EntryDef()
    entry._declare("first", annotate(first))
    cached = entry.config
    with pytest.raises(ValueError, match="Conflicting path configurations"):
        entry._declare("incoming", annotate(incoming))
    assert entry.config is cached
    assert tuple(entry._declarations) == ("first",)


@pytest.mark.parametrize("raises", [False, True])
def test_comparison_failure_rolls_back_without_partial_entry_changes(raises) -> None:
    failure = ValueError("comparison failed")

    class Reject(Metadata):
        def equals(self, other: Metadata) -> bool:
            if raises:
                raise failure
            return False

    original, shared, untouched = Reject(), Metadata(), Metadata()
    store = _Store()
    store.declare(
        {
            "value": leaf(
                metadata={
                    "shared": shared,
                    "key": original,
                    "untouched": untouched,
                }
            )
        }
    )
    entry = store.entry_def("value")
    snapshot = entry.metadata
    owners = dict(entry._declarations)
    metadata_owners = {
        key: dict(owners) for key, owners in entry._metadata_declarations.items()
    }
    with pytest.raises(ValueError, match="Context path 'value'") as caught:
        store.declare(
            {
                "new": leaf(),
                "value": leaf(
                    metadata={
                        "temporary": Metadata(),
                        "shared": shared,
                        "key": Reject(),
                        "unvisited": Metadata(),
                        "untouched": untouched,
                    }
                ),
            }
        )
    if raises:
        assert caught.value is failure
    assert entry.metadata == snapshot
    assert all(entry.metadata[key] is value for key, value in snapshot.items())
    assert entry._declarations == owners
    assert entry._metadata_declarations == metadata_owners
    assert store.entry_defs == {"": store.entry_def(""), "value": entry}


def test_later_conflict_withdraws_only_incoming_metadata() -> None:
    original = Description("original")
    ctx = Context()
    store = ctx._store
    store.declare({"first": leaf(metadata={"docs": original}), "last": leaf()})

    ctx.set("first", "runtime value")
    entry = store.entry_def("first")
    with pytest.raises(ValueError, match="Conflicting path configurations"):
        store.declare(
            {
                "new": {"leaf": leaf()},
                "first": leaf(metadata={"temporary": Metadata()}),
                "last": leaf(mode="register"),
            }
        )
    assert entry.metadata == {"docs": original}
    assert tuple(entry._metadata_declarations) == ("docs",)
    assert ctx.get("first") == "runtime value"
    ctx.dispose()


def test_disjoint_metadata_keys_have_independent_ownership() -> None:
    store = _Store()
    store.declare({"group": {"value": leaf()}})
    root_marker, leaf_marker = Metadata(), Metadata()
    remove_root = store.declare({"": container(metadata={"docs": root_marker})})
    remove_leaf = store.declare(
        {
            "group": {
                "value": leaf(metadata={"docs": leaf_marker, "__proto__": root_marker})
            }
        }
    )
    definition = store.entry_def("group.value")
    cached = definition.config
    remove_root()
    assert store.entry_def("").metadata == {}
    assert definition.config is cached
    assert definition.metadata["docs"] is leaf_marker
    remove_leaf()
    assert definition.metadata == {}


def test_replacing_representative_releases_old_metadata_and_config() -> None:
    store = _Store()
    first = EquivalentDescription("one")
    remove_first = store.declare({"value": leaf(metadata={"key": first})})
    original_ref = weakref.ref(first)
    entry = store.entry_def("value")
    config_ref = weakref.ref(entry.config)
    assert entry.metadata["key"] is first
    second = EquivalentDescription("one")
    remove_second = store.declare({"value": leaf(metadata={"key": second})})
    del first
    remove_first()
    gc.collect()
    assert original_ref() is None
    assert config_ref() is None
    assert entry.metadata["key"] is second
    remove_second()
    assert not entry._declarations and not entry._metadata_declarations


def test_dict_input_preserves_representatives_without_sharing_ownership() -> None:
    source = _Store()
    a, b = EquivalentDescription("one"), EquivalentDescription("one")
    declaration = {"value": leaf(metadata={"docs": a})}
    remove_a = source.declare(declaration)
    remove_b = source.declare({"value": leaf(metadata={"docs": b})})
    target = _Store()
    target.declare(declaration)
    remove_a()
    assert source.entry_def("value").metadata["docs"] is b
    assert target.entry_def("value").metadata["docs"] is a
    remove_b()
    assert target.entry_def("value").metadata["docs"] is a


def test_empty_root_contributions_keep_original_config() -> None:
    store = _Store()
    removes = [store.declare({f"p{i}": leaf()}) for i in range(100)]
    root = store.entry_def("")
    cached = root.config
    for _ in range(100):
        remove = store.declare({"temporary": leaf()})
        assert root.config is cached
        remove()
        assert root.config is cached
    for remove in removes:
        remove()
    assert root.config is cached


def test_new_declaration_gets_a_fresh_entry() -> None:
    store = _Store()
    remove = store.declare({"value": leaf(metadata={"old": Metadata()})})
    old = store.entry_def("value")
    remove()
    replacement = container(metadata={"new": Metadata()})
    store.declare({"value": {"": replacement}})
    entry = store.entry_def("value")
    assert not old.alive and old is not entry
    assert entry.config is replacement.config
    assert entry.metadata == replacement.metadata


def test_metadata_snapshots_are_lazy_cached_and_only_invalidated_by_visible_changes() -> (
    None
):
    store = _Store()
    store.declare({"value": leaf()})
    entry = store.entry_def("value")
    assert entry._metadata is None
    empty = entry.metadata
    assert entry.metadata is empty
    marker = Metadata()
    remove = store.declare({"value": leaf(metadata={"docs": marker})})
    assert entry._metadata is None
    assert empty == {}
    snapshot = entry.metadata
    assert snapshot["docs"] is marker
    assert entry.metadata is snapshot
    duplicate = store.declare({"value": leaf(metadata={"docs": marker})})
    assert entry.metadata is snapshot
    remove()
    assert entry.metadata is snapshot
    duplicate()
    assert entry._metadata is None
    assert entry.metadata == {}
    assert snapshot["docs"] is marker
    with pytest.raises(TypeError):
        snapshot["docs"] = Metadata()


def test_configs_compare_role_and_mode_independently_of_metadata() -> None:
    configs = [ContainerConfig(), LeafConfig(), LeafConfig(mode="register")]
    for i, first in enumerate(configs):
        for j, second in enumerate(configs):
            assert first.equals(second) == (i == j)
    assert ContainerConfig().equals(ContainerConfig())
    assert LeafConfig().equals(LeafConfig())

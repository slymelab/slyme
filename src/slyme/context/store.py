# Copyright 2026 The SlymeLab Team
# SPDX-License-Identifier: MIT

"""Path declarations, live definitions and storage for a root Context."""

from __future__ import annotations

import weakref
from abc import ABC, abstractmethod
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Generic, Literal, NoReturn, TypeAlias, Union, cast, final

from typing_extensions import TypeVar

from slyme.utils.exception import enrich_exception, exception_group

from .scope import Binding, Identity, Scope, ScopeBinding, identities, normalize_binding

__all__ = [
    "Config",
    "ContainerConfig",
    "ContextPathError",
    "Declaration",
    "DeclarationTree",
    "EntryDef",
    "LeafConfig",
    "Metadata",
    "container",
    "leaf",
]


class ContextPathError(KeyError):
    """A Context path cannot be resolved or changed as requested."""


@dataclass(frozen=True)
class Metadata:
    """Immutable auxiliary data with identity compatibility by default.

    Override equals for content equivalence. It must be synchronous, pure,
    stable, reflexive, symmetric and transitive. Equivalent objects must be
    interchangeable for consumers. Comparisons must not read or modify
    the store or external state.
    The framework accepts identical objects without calling equals.
    """

    def equals(self, other: Metadata) -> bool:
        """Whether two markers are equivalent, without combining their data."""
        return self is other


@final
@dataclass(frozen=True, kw_only=True)
class LeafConfig:
    """Write mode and storage policy of one declared leaf."""

    mode: Literal["assign", "register"] = "assign"
    scoped: bool = True

    def equals(self, other: Config) -> bool:
        return (
            isinstance(other, LeafConfig)
            and self.mode == other.mode
            and self.scoped == other.scoped
        )


@final
@dataclass(frozen=True)
class ContainerConfig:
    """The container role of a declared path."""

    def equals(self, other: Config) -> bool:
        return isinstance(other, ContainerConfig)


Config: TypeAlias = LeafConfig | ContainerConfig


@dataclass(frozen=True)
class Declaration:
    """One owner's configuration and immutable metadata mapping."""

    config: Config
    metadata: Mapping[str, Metadata] = field(default_factory=dict, kw_only=True)

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", MappingProxyType(dict(self.metadata)))


# Resolve Declaration here so get_type_hints() works outside this module.
DeclarationTree: TypeAlias = dict[str, Union[Declaration, "DeclarationTree"]]


def leaf(
    *,
    mode: Literal["assign", "register"] = "assign",
    scoped: bool = True,
    metadata: Mapping[str, Metadata] | None = None,
) -> Declaration:
    """Describe a scoped leaf, or share one slot per root with scoped=False.

    A shared slot is visible even for local reads and cannot be rebound.
    Its write mode still controls assignment versus owned registration.
    """
    return Declaration(
        LeafConfig(mode=mode, scoped=scoped),
        metadata={} if metadata is None else metadata,
    )


def container(*, metadata: Mapping[str, Metadata] | None = None) -> Declaration:
    """Describe the container at a declaration dict's empty key."""
    return Declaration(ContainerConfig(), metadata={} if metadata is None else metadata)


_ConfigT = TypeVar("_ConfigT", bound=Config, covariant=True, default=Config)


@dataclass(frozen=True, eq=False)
class EntryDef(Generic[_ConfigT]):
    """Live, read-only definition of a declared path, independent of value storage.

    Withdrawing the last declaration or disposing the root invalidates the
    definition. Declaring the same path again creates a different definition.
    """

    # OrderedDict keeps first-owner lookup efficient after arbitrary withdrawals.
    _declarations: OrderedDict[Hashable, Declaration] = field(
        default_factory=OrderedDict, init=False, repr=False
    )
    _metadata_declarations: dict[str, OrderedDict[Hashable, Metadata]] = field(
        default_factory=dict, init=False, repr=False
    )
    _metadata: Mapping[str, Metadata] | None = field(
        default=None, init=False, repr=False
    )

    @property
    def alive(self) -> bool:
        """Whether at least one declaration owns this entry."""
        return bool(self._declarations)

    @property
    def config(self) -> _ConfigT:
        """The earliest active owner's original configuration."""
        first = next(iter(self._declarations.values()), None)
        if first is None:
            raise LookupError("Entry is no longer declared.")
        return cast(_ConfigT, first.config)

    @property
    def metadata(self) -> Mapping[str, Metadata]:
        """A cached read-only snapshot of the current metadata representatives."""
        if not self.alive:
            raise LookupError("Entry is no longer declared.")
        metadata = self._metadata
        if metadata is None:
            metadata = MappingProxyType(
                {
                    key: next(iter(owners.values()))
                    for key, owners in self._metadata_declarations.items()
                }
            )
            object.__setattr__(self, "_metadata", metadata)
        return metadata

    def _declare(self, declaration_id: Hashable, declaration: Declaration) -> None:
        """Validate and register contributions in one pass, rolling back on failure."""
        if self.alive:
            first = self.config
            if first is not declaration.config and not first.equals(declaration.config):
                raise ValueError(
                    f"Conflicting path configurations: {first!r} and {declaration.config!r}."
                )
        self._declarations[declaration_id] = declaration
        changed = False
        try:
            for key, incoming in declaration.metadata.items():
                owners = self._metadata_declarations.get(key)
                if owners is None:
                    owners = self._metadata_declarations[key] = OrderedDict()
                    changed = True
                else:
                    representative = next(iter(owners.values()))
                    if representative is not incoming and not representative.equals(
                        incoming
                    ):
                        raise ValueError(f"Conflicting metadata for key {key!r}.")
                owners[declaration_id] = incoming
        except BaseException:
            self._undeclare(declaration_id)
            raise
        if changed:
            object.__setattr__(self, "_metadata", None)

    def _undeclare(self, declaration_id: Hashable) -> None:
        """Withdraw complete or partial contributions without comparing metadata."""
        declaration = self._declarations.pop(declaration_id)
        changed = not self.alive
        for key in declaration.metadata:
            owners = self._metadata_declarations.get(key)
            if owners is None:
                continue
            representative = next(iter(owners.values()))
            owners.pop(declaration_id, None)
            if not owners:
                del self._metadata_declarations[key]
                changed = True
            elif representative is not next(iter(owners.values())):
                changed = True
        if changed:
            object.__setattr__(self, "_metadata", None)

    def _clear(self) -> None:
        """Invalidate all remaining declarations when the root is disposed."""
        self._declarations.clear()
        self._metadata_declarations.clear()
        object.__setattr__(self, "_metadata", None)


_ReadMarker = Enum("_ReadMarker", ["MISSING", "CONTAINER"])
_MISSING = _ReadMarker.MISSING
_CONTAINER = _ReadMarker.CONTAINER


@dataclass(frozen=True, slots=True, eq=False)
class _Token:
    """A unique installation and the Scope that wrote it."""

    scope: Scope


class _IdentityData:
    __slots__ = ("scopes", "token", "value")

    def __init__(self) -> None:
        self.token: _Token | None = None
        self.value: Any = _MISSING
        self.scopes: set[Scope] = set()


class _ContainerEntry:
    """One branch of the path tree. Children are keyed by a single segment."""

    __slots__ = ("definition", "children", "__weakref__")

    def __init__(self) -> None:
        self.definition: EntryDef[ContainerConfig] = EntryDef()
        self.children: dict[str, _Entry] = {}

    def get(self, scope: Scope, *, local: bool = False) -> _ReadMarker:
        return _CONTAINER

    def exists(self, scope: Scope, *, local: bool = False) -> bool:
        return True

    def keys(self, scope: Scope, *, local: bool) -> tuple[str, ...]:
        return tuple(
            key
            for key, child in self.children.items()
            if child.exists(scope, local=local)
        )

    def to_dict(self, scope: Scope, *, local: bool) -> dict[str, Any]:
        result = {}
        for key, child in self.children.items():
            if isinstance(child, _ContainerEntry):
                result[key] = child.to_dict(scope, local=local)
            else:
                value = child.get(scope, local=local)
                if value is not _MISSING:
                    result[key] = value
        return result

    def flatten(self, scope: Scope, path: str, *, local: bool) -> dict[str, Any]:
        result = {}
        for leaf_path, leaf in self._iter_leaves(path):
            value = leaf.get(scope, local=local)
            if value is not _MISSING:
                result[leaf_path] = value
        return result

    def delete(self, scope: Scope, path: str) -> None:
        """Check the whole subtree before changing even the first value."""
        leaves = []
        for leaf_path, leaf in self._iter_leaves(path):
            leaf._require_assign(leaf_path)
            leaves.append(leaf)
        for leaf in leaves:
            leaf._delete(scope)

    def _iter_leaves(self, path: str) -> Iterator[tuple[str, _LeafEntry]]:
        for key, child in self.children.items():
            child_path = ".".join((path, key)) if path else key
            if isinstance(child, _ContainerEntry):
                yield from child._iter_leaves(child_path)
            else:
                yield child_path, child


class _LeafEntry(ABC):
    """A field definition and its storage, accessed through the caller's Scope."""

    __slots__ = ("definition", "__weakref__")

    def __init__(self) -> None:
        self.definition: EntryDef[LeafConfig] = EntryDef()

    @abstractmethod
    def binding(self, scope: Scope) -> ScopeBinding | None: ...

    @abstractmethod
    def identities(
        self, scope: Scope, *, local: bool = False
    ) -> Iterator[Identity]: ...

    @abstractmethod
    def check_binding(
        self, scope: Scope, path: str, binding: ScopeBinding | None
    ) -> tuple[_ScopedEntry, ScopeBinding | None]:
        """Return the writable entry and its current binding, or reject the change."""

    @abstractmethod
    def get(self, scope: Scope, *, local: bool = False) -> Any: ...

    def exists(self, scope: Scope, *, local: bool = False) -> bool:
        return self.get(scope, local=local) is not _MISSING

    def set(self, scope: Scope, path: str, value: Any) -> None:
        self._require_assign(path)
        self._write(scope, value)

    def delete(self, scope: Scope, path: str) -> None:
        self._require_assign(path)
        self._delete(scope)

    def register(self, scope: Scope, path: str, value: Any) -> Callable[[], None]:
        """Own one installation, not any replacement at the same path or Identity."""
        if self.definition.config.mode != "register":
            raise ContextPathError(
                f"Path {path!r} uses 'assign' mode; "
                "this operation requires 'register' mode."
            )
        if self.exists(scope, local=True):
            raise ContextPathError(f"Cannot register existing local path {path!r}.")
        token = _Token(scope)
        identity = self._write(scope, value, token=token)
        return lambda: self._withdraw(identity, token)

    @property
    @abstractmethod
    def scopes(self) -> tuple[Scope, ...]: ...

    @abstractmethod
    def restore_scope(self, scope: Scope) -> bool: ...

    @abstractmethod
    def release_scope(self, scope: Scope) -> None: ...

    @abstractmethod
    def clear(self) -> None: ...

    def _require_assign(self, path: str) -> None:
        if self.definition.config.mode != "assign":
            raise ContextPathError(
                f"Path {path!r} uses 'register' mode; "
                "this operation requires 'assign' mode."
            )

    @abstractmethod
    def _write(
        self, scope: Scope, value: Any, *, token: _Token | None = None
    ) -> Identity: ...

    @abstractmethod
    def _delete(self, scope: Scope) -> None: ...

    @abstractmethod
    def _withdraw(self, identity: Identity, token: _Token) -> None: ...


class _SharedEntry(_LeafEntry):
    """All Scopes use the same binding; reading the value needs no lookup."""

    __slots__ = ("_binding", "token", "value")
    scopes: tuple[Scope, ...] = ()

    def __init__(self) -> None:
        super().__init__()
        self.token: _Token | None = None
        self.value: Any = _MISSING
        self._binding = ScopeBinding(blocked=True)

    def binding(self, scope: Scope) -> ScopeBinding:
        return self._binding

    def identities(self, scope: Scope, *, local: bool = False) -> Iterator[Identity]:
        return iter(self._binding.identities)

    def check_binding(
        self, scope: Scope, path: str, binding: ScopeBinding | None
    ) -> NoReturn:
        raise ContextPathError(
            f"Shared path {path!r} has a fixed binding and cannot be rebound."
        )

    def get(self, scope: Scope, *, local: bool = False) -> Any:
        return self.value

    def restore_scope(self, scope: Scope) -> bool:
        """Shared slots have no Scope ownership to restore."""
        return False

    def release_scope(self, scope: Scope) -> None:
        """The store owns the slot independently of Scope viewers."""

    def clear(self) -> None:
        self.token = None
        self.value = _MISSING

    def _write(
        self, scope: Scope, value: Any, *, token: _Token | None = None
    ) -> Identity:
        self.value = value
        self.token = token
        return self._binding.identity

    def _delete(self, scope: Scope) -> None:
        self.clear()

    def _withdraw(self, identity: Identity, token: _Token) -> None:
        if token is self.token:
            self.clear()


class _ScopedEntry(_LeafEntry):
    """Own one field's identities and values, independently of store indexes.

    Saved bindings outlive active data while their Scopes remain reachable.
    Reads never acquire ownership; the last retaining Scope releases the data.
    """

    __slots__ = ("_data", "_scope_bindings")

    def __init__(self) -> None:
        super().__init__()
        self._data: dict[Identity, _IdentityData] = {}
        self._scope_bindings: weakref.WeakKeyDictionary[Scope, ScopeBinding] = (
            weakref.WeakKeyDictionary()
        )

    def binding(self, scope: Scope) -> ScopeBinding | None:
        return self._scope_bindings.get(scope)

    def identities(self, scope: Scope, *, local: bool = False) -> Iterator[Identity]:
        return identities(scope, self._scope_bindings, local=local)

    def check_binding(
        self, scope: Scope, path: str, binding: ScopeBinding | None
    ) -> tuple[_ScopedEntry, ScopeBinding | None]:
        """Protect the writer's first Identity, not its fallback or parent policy."""
        previous = self._scope_bindings.get(scope)
        if previous is not None and (
            binding is None or previous.identity is not binding.identity
        ):
            token = self._data[previous.identity].token
            if token is not None and token.scope is scope:
                raise ContextPathError(
                    f"Cannot change the write Identity of registered path {path!r} "
                    "before withdrawing its registration."
                )

        return self, previous

    def replace_binding(
        self, scope: Scope, previous: ScopeBinding | None, binding: ScopeBinding | None
    ) -> None:
        if binding is None:
            self._scope_bindings.pop(scope, None)
        else:
            self._scope_bindings[scope] = binding
            self._retain(scope, binding.identities)
        if previous is not None:
            removed = set(previous.identities)
            if binding is not None:
                removed.difference_update(binding.identities)
            self._release(scope, removed)

    def get(self, scope: Scope, *, local: bool = False) -> Any:
        """Return the first visible value, or _MISSING without acquiring ownership."""
        for identity in self.identities(scope, local=local):
            data = self._data.get(identity)
            if data is not None and data.value is not _MISSING:
                return data.value
        return _MISSING

    @property
    def scopes(self) -> tuple[Scope, ...]:
        """Snapshot Scopes retaining identity data, excluding inactive identities."""
        return tuple(
            dict.fromkeys(
                scope for data in self._data.values() for scope in data.scopes
            )
        )

    def restore_scope(self, scope: Scope) -> bool:
        """Retain the saved Identities, or report that this Scope has no binding."""
        binding = self._scope_bindings.get(scope)
        if binding is None:
            return False
        self._retain(scope, binding.identities)
        return True

    def release_scope(self, scope: Scope) -> None:
        """Release data after its last retaining Scope, keeping binding policy."""
        binding = self._scope_bindings.get(scope)
        if binding is not None:
            self._release(scope, binding.identities)

    def clear(self) -> None:
        """Clear values and saved identities."""
        self._data.clear()
        self._scope_bindings.clear()

    def _write(
        self, scope: Scope, value: Any, *, token: _Token | None = None
    ) -> Identity:
        binding = self._scope_bindings.get(scope)
        if binding is None:
            binding = self._scope_bindings[scope] = ScopeBinding()
            self._retain(scope, binding.identities)
        data = self._data[binding.identity]
        data.value = value
        data.token = token
        return binding.identity

    def _delete(self, scope: Scope) -> None:
        binding = self._scope_bindings.get(scope)
        if binding is not None:
            self._data[binding.identity].value = _MISSING

    def _withdraw(self, identity: Identity, token: _Token) -> None:
        """A previous installation may have lost its last retaining Scope."""
        data = self._data.get(identity)
        if data is not None and data.token is token:
            data.token = None
            data.value = _MISSING

    def _retain(self, scope: Scope, targets: Iterable[Identity]) -> None:
        for identity in targets:
            data = self._data.get(identity)
            if data is None:
                data = self._data[identity] = _IdentityData()
            data.scopes.add(scope)

    def _release(self, scope: Scope, removed: Iterable[Identity]) -> None:
        # Failed acquisition releases even the bindings not yet restored.
        for identity in removed:
            data = self._data.get(identity)
            if data is not None:
                data.scopes.discard(scope)
                if not data.scopes:
                    del self._data[identity]


_Entry: TypeAlias = _ContainerEntry | _LeafEntry


def _make_entry(config: Config) -> _Entry:
    if isinstance(config, ContainerConfig):
        return _ContainerEntry()
    return _ScopedEntry() if config.scoped else _SharedEntry()


@dataclass(slots=True)
class _ScopeUsage:
    """Current viewers and scoped paths to revisit after a gap in ownership."""

    viewers: set[object] = field(default_factory=set)
    paths: set[str] = field(default_factory=set)

    def apply_binding(
        self,
        scope: Scope,
        path: str,
        leaf: _ScopedEntry,
        previous: ScopeBinding | None,
        binding: ScopeBinding | None,
    ) -> None:
        leaf.replace_binding(scope, previous, binding)
        if binding is None:
            self.paths.discard(path)
        else:
            self.paths.add(path)


class _Store:
    """Own the entries and Scope registrations shared by one Context tree."""

    def __init__(self) -> None:
        root = _ContainerEntry()
        root.definition._declare(object(), container())
        self._entries: dict[str, _Entry] = {"": root}
        self._scope_usages: weakref.WeakKeyDictionary[Scope, _ScopeUsage] = (
            weakref.WeakKeyDictionary()
        )

    def declare(self, declaration: DeclarationTree) -> Callable[[], None]:
        """Record each installed path for rollback or Lifecycle-owned withdrawal."""
        declarations = self._normalize_declaration(declaration)
        declaration_id = object()
        paths: list[str] = []

        def dispose() -> None:
            errors: list[BaseException] = []
            for path in reversed(paths):
                try:
                    definition = self._entries[path].definition
                    definition._undeclare(declaration_id)
                    if not definition.alive:
                        self._delete_entry(path)
                except BaseException as error:
                    errors.append(error)
            if errors:
                raise exception_group("Failed to release declaration", errors)

        try:
            for path, contribution in declarations:
                entry = self._entries.get(path)
                fresh = entry is None
                if entry is None:
                    entry = _make_entry(contribution.config)
                try:
                    entry.definition._declare(declaration_id, contribution)
                except Exception as error:
                    enrich_exception(error, f"Context path {path!r}.")
                    raise
                if fresh:
                    self._set_entry(path, entry)
                paths.append(path)
        except BaseException:
            dispose()
            raise
        return dispose

    def entry_def(
        self,
        path: str,
        *,
        role: Literal["leaf", "container"] | None = None,
    ) -> EntryDef:
        """Return the live definition, independently of visible values."""
        if role == "leaf":
            return self._leaf(path).definition
        if role == "container":
            return self._container(path).definition
        return self._entry(path).definition

    @property
    def entry_defs(self) -> Mapping[str, EntryDef]:
        """Map paths to live definitions in a read-only, declaration-order snapshot."""
        return MappingProxyType(
            {path: entry.definition for path, entry in self._entries.items()}
        )

    def binding(self, scope: Scope, path: str) -> ScopeBinding | None:
        return self._leaf(path).binding(scope)

    def identities(
        self, scope: Scope, path: str, *, local: bool = False
    ) -> Iterator[Identity]:
        return self._leaf(path).identities(scope, local=local)

    def bind(self, scope: Scope, path: str, binding: Binding) -> None:
        """Replace or remove a scoped binding after validating its write Identity."""
        route = normalize_binding(binding)
        leaf, previous = self._leaf(path).check_binding(scope, path, route)
        self._scope_usages[scope].apply_binding(scope, path, leaf, previous, route)

    def install_bindings(self, scope: Scope, bindings: Mapping[str, Binding]) -> None:
        """Validate the whole batch once before changing any binding."""
        changes = []
        for path, binding in bindings.items():
            route = normalize_binding(binding)
            leaf, previous = self._leaf(path).check_binding(scope, path, route)
            changes.append((path, leaf, previous, route))

        usage = self._scope_usages[scope]
        for path, leaf, previous, route in changes:
            usage.apply_binding(scope, path, leaf, previous, route)

    def get(self, scope: Scope, path: str, *, local: bool = False) -> Any:
        return self._entry(path).get(scope, local=local)

    def exists(self, scope: Scope, path: str, *, local: bool = False) -> bool:
        return self._entry(path).exists(scope, local=local)

    def keys(self, scope: Scope, path: str, *, local: bool) -> tuple[str, ...]:
        return self._container(path).keys(scope, local=local)

    def to_dict(self, scope: Scope, path: str, *, local: bool) -> dict[str, Any]:
        return self._container(path).to_dict(scope, local=local)

    def flatten(self, scope: Scope, path: str, *, local: bool) -> dict[str, Any]:
        return self._container(path).flatten(scope, path, local=local)

    def set(self, scope: Scope, path: str, value: Any) -> None:
        leaf = self._leaf(path)
        leaf.set(scope, path, value)
        if leaf.definition.config.scoped:
            self._scope_usages[scope].paths.add(path)

    def delete(self, scope: Scope, path: str) -> None:
        """Delete assignments, preserving bindings, declarations and effects."""
        self._entry(path).delete(scope, path)

    def register(self, scope: Scope, path: str, value: Any) -> Callable[[], None]:
        leaf = self._leaf(path)
        dispose = leaf.register(scope, path, value)
        if leaf.definition.config.scoped:
            self._scope_usages[scope].paths.add(path)
        return dispose

    def acquire_scope(self, viewer: object, requested_scope: Scope) -> None:
        """Register all viewers before restoring bindings; Context owns rollback."""
        usages = self._scope_usages
        restored_scopes: list[Scope] = []
        for scope in requested_scope.lineage():
            usage = usages.get(scope)
            if usage is None:
                usage = usages[scope] = _ScopeUsage()
            elif not usage.viewers:
                restored_scopes.append(scope)
            usage.viewers.add(viewer)
        for scope in restored_scopes:
            # Only the current leaf can tell whether an idle path still has a binding.
            paths = usages[scope].paths
            for path in tuple(paths):
                entry = self._entries.get(path)
                if (
                    entry is None
                    or isinstance(entry, _ContainerEntry)
                    or not entry.restore_scope(scope)
                ):
                    paths.remove(path)

    def release_scope(self, viewer: object, requested_scope: Scope) -> None:
        """Release one registered viewer exactly once, even after restoration fails."""
        errors = []
        for scope in requested_scope.lineage():
            usage = self._scope_usages[scope]
            usage.viewers.remove(viewer)
            if usage.viewers:
                continue
            for path in usage.paths:
                try:
                    # Failed restoration can leave other idle paths unexamined.
                    entry = self._entries.get(path)
                    if entry is not None and not isinstance(entry, _ContainerEntry):
                        entry.release_scope(scope)
                except BaseException as e:
                    errors.append(e)
        if errors:
            raise exception_group("Failed to release expired Scopes", errors)

    def dispose(self) -> None:
        """Release all storage and invalidate definitions when the root Context ends."""
        while self._entries:
            _, entry = self._entries.popitem()
            entry.definition._clear()
            if isinstance(entry, _ContainerEntry):
                entry.children.clear()
            else:
                entry.clear()
        self._scope_usages.clear()

    def _entry(self, path: str) -> _Entry:
        """Use the flat index without splitting the path."""
        try:
            return self._entries[path]
        except KeyError as error:
            if path.startswith(".") or path.endswith(".") or ".." in path:
                raise ValueError(f"Invalid Context path: {path!r}.") from error
            raise ContextPathError(f"Context path {path!r} is not declared.") from error

    def _leaf(self, path: str) -> _LeafEntry:
        entry = self._entry(path)
        if isinstance(entry, _ContainerEntry):
            raise ContextPathError(
                f"Context path {path!r} is declared as a container, not a leaf."
            )
        return entry

    def _container(self, path: str) -> _ContainerEntry:
        entry = self._entry(path)
        if not isinstance(entry, _ContainerEntry):
            raise ContextPathError(
                f"Context path {path!r} is declared as a leaf, not a container."
            )
        return entry

    @staticmethod
    def _normalize_declaration(
        tree: DeclarationTree, path: str = ""
    ) -> list[tuple[str, Declaration]]:
        """Check keys and entry roles while flattening in tree order."""
        if "" in tree:
            declaration = tree[""]
            if isinstance(declaration, dict) or isinstance(
                declaration.config, LeafConfig
            ):
                raise TypeError(
                    f"Invalid current-entry declaration at {path!r}: "
                    "the empty key must contain container()."
                )
        else:
            declaration = container()
        result: list[tuple[str, Declaration]] = [(path, declaration)]
        for key, value in tree.items():
            if key == "":
                continue
            if "." in key:
                raise ValueError(
                    f"Invalid Context key {key!r} at {path or '<root>'!r}: "
                    "expected a key without dots."
                )
            child_path = ".".join((path, key)) if path else key
            if isinstance(value, dict):
                result.extend(_Store._normalize_declaration(value, child_path))
            elif isinstance(value.config, LeafConfig):
                result.append((child_path, value))
            else:
                raise TypeError(
                    f"Invalid Context declaration at {child_path!r}: "
                    "expected a dict or leaf()."
                )
        return result

    def _set_entry(self, path: str, entry: _Entry) -> None:
        """Each declaration installs its ancestors before their children."""
        parent_path, _, key = path.rpartition(".")
        self._container(parent_path).children[key] = entry
        self._entries[path] = entry

    def _delete_entry(self, path: str) -> None:
        """Reverse withdrawal keeps the parent declared until its children are gone."""
        parent_path, _, key = path.rpartition(".")
        del self._container(parent_path).children[key]
        entry = self._entries.pop(path)
        if not isinstance(entry, _ContainerEntry):
            for scope in entry.scopes:
                self._scope_usages[scope].paths.remove(path)
            entry.clear()

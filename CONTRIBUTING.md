# Contributing to Slyme

Thank you for helping improve Slyme. Changes should be small enough to review,
covered by tests, and compatible with every supported Python version.

## Development setup

Install [uv](https://docs.astral.sh/uv/), clone the repository, and create the
locked development environment:

~~~bash
uv sync --locked --all-groups
uv run pre-commit install --install-hooks
~~~

The second command installs both commit-time checks and the pre-push test hook.
The repository supports Python 3.10 through 3.14; CI exercises the complete
matrix.

## Python style guide

Follow [PEP 8](https://peps.python.org/pep-0008/) and use Ruff for formatting
and import order. Choose names, access conventions and module boundaries that
fit Python. Other Slyme implementations need not mirror this layout.

### Names and visibility

- Use `CapWords` for classes and type aliases, `snake_case` for functions,
  methods and attributes, and `UPPER_CASE` for constants. Name the concept:
  `Declaration` describes one entry; `DeclarationTree` is the nested dict
  accepted by `Context.declare()`.
- List public exports in `__all__` and explicitly re-export package APIs from
  `__init__.py`. Prefix implementation types and helpers with one underscore.
  A test may import an internal type directly without making it public.
- Choose member names relative to the class. An internal class can expose
  ordinary operations to its callers (`_ScopedEntry.get`) and keep its own
  details internal (`_ScopedEntry._data`). A public class can have internal
  operations: users read `EntryDef.metadata`, while `_Store` calls
  `EntryDef._declare()` and `EntryDef._undeclare()` to manage ownership.
- A leading underscore signals intent, not enforced access control. Reserve
  double leading underscores for avoiding name collisions in subclasses.

### Organization

- Keep stateless factories with the types they construct. For example,
  `leaf()` and `container()` build declarations without a running Context.
- Introduce related types together and put base classes before their
  implementations. Keep type aliases and helpers near the code they describe.
- Start a class with its state and initialization, then group operations by
  purpose, followed by implementation helpers. Keep related methods together
  even when their decorators differ (for example, `entry_def` and `entry_defs`).
- Keep paired operations adjacent and use a similar method order across
  implementations of the same interface. Do not add wrappers or dummy methods
  just to make classes look alike.

### Type annotations

Use `from __future__ import annotations` in every Python module; Ruff enforces
this convention. Annotations remain unevaluated strings, including on callbacks
created at runtime. Revisit the import when the minimum Python version reaches
3.14, checking runtime annotation introspection before adopting native deferred
evaluation.

## Quality gates

Run the same gates as CI before opening a pull request:

~~~bash
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
uv run pre-commit run --all-files
~~~

Pytest enforces branch coverage of at least 90%. Add focused regression tests
for bugs and cover synchronous and asynchronous behavior when both are part of
the affected API. Hypothesis is available for invariant and round-trip tests.

To build and inspect the release artifacts locally:

~~~bash
uv run python -m build
uv run twine check --strict dist/*
~~~

Documentation requires Node.js 24:

~~~bash
npm ci --prefix docs
npm run --prefix docs docs:build
~~~

## Pull requests

- Discuss significant public API changes in an issue first.
- Update documentation and CHANGELOG.md for user-visible changes.
- Keep unrelated refactors out of a focused fix.
- Do not edit uv.lock manually; regenerate it with uv lock.
- Never include secrets, credentials, private data, or generated environments.

All GitHub Actions are pinned to immutable commit SHAs. Dependabot maintains
Python, documentation, and Actions dependencies. Releases use PyPI trusted
publishing and build provenance attestations; maintainers should not add a PyPI
API token to repository secrets.

Please report vulnerabilities through the process in [SECURITY.md](SECURITY.md),
not through a public issue.

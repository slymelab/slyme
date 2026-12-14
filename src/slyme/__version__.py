# Copyright 2026 The SlymeLab Team
# SPDX-License-Identifier: MIT

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("slyme")
except PackageNotFoundError:
    __version__ = "0.0.0.dev"

__all__ = ["__version__"]

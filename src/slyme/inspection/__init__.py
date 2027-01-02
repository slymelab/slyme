# Copyright 2026 The SlymeLab Team
# SPDX-License-Identifier: MIT

"""Inspect static structure using Tree rules."""

from __future__ import annotations

from .core import InspectionChild, InspectionGraph, InspectionObject, inspect

__all__ = ["inspect", "InspectionGraph", "InspectionObject", "InspectionChild"]

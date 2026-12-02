"""Declarative base for ``simple_module_ai`` tables."""

from __future__ import annotations

from simple_module_db.models.base import create_module_base

Base = create_module_base("ai")

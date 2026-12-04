"""Declarative base for ``simple_module_search``."""

from __future__ import annotations

from simple_module_db.models.base import create_module_base

from sm_search.core import constants

Base = create_module_base(constants.BASE_NAME)

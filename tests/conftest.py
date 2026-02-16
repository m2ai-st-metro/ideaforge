"""Shared test fixtures for IdeaForge."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from ideaforge.db import get_connection, init_db


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """Provide a temporary database path."""
    path = tmp_path / "test_ideaforge.db"
    init_db(path)
    return path


@pytest.fixture
def conn(db_path: Path) -> sqlite3.Connection:
    """Provide a database connection to a fresh test DB."""
    connection = get_connection(db_path)
    yield connection  # type: ignore[misc]
    connection.close()

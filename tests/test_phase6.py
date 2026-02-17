"""Tests for Phase 6 features: run logging, export --all CLI glue."""

from __future__ import annotations

import json
from pathlib import Path

from ideaforge.cli import _log_run


class TestRunLogging:
    def test_log_run_creates_file(self, tmp_path: Path, monkeypatch):
        monkeypatch.setattr("ideaforge.cli.DATA_DIR", tmp_path)
        _log_run(signals_found=10, signals_inserted=5, duration=12.3)

        log_path = tmp_path / "runs.log"
        assert log_path.exists()

        lines = log_path.read_text().strip().split("\n")
        assert len(lines) == 1

        entry = json.loads(lines[0])
        assert entry["signals_found"] == 10
        assert entry["signals_inserted"] == 5
        assert entry["duration"] == 12.3
        assert "timestamp" in entry

    def test_log_run_appends(self, tmp_path: Path, monkeypatch):
        monkeypatch.setattr("ideaforge.cli.DATA_DIR", tmp_path)
        _log_run(signals_found=10, duration=1.0)
        _log_run(signals_found=20, duration=2.0)

        log_path = tmp_path / "runs.log"
        lines = log_path.read_text().strip().split("\n")
        assert len(lines) == 2

        assert json.loads(lines[0])["signals_found"] == 10
        assert json.loads(lines[1])["signals_found"] == 20

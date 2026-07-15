"""Tests for the single-compile lock that prevents concurrent-trigger races."""

from __future__ import annotations

import json
import os
import time

import pytest

import llm_memory.compile as compile_mod


@pytest.fixture
def lock_in_tmp(tmp_path, monkeypatch):
    """Point the compile lock at an isolated tmp directory."""
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    lock_file = state_dir / "compile.lock"
    monkeypatch.setattr(compile_mod, "STATE_DIR", state_dir)
    monkeypatch.setattr(compile_mod, "COMPILE_LOCK_FILE", lock_file)
    return lock_file


class TestCompileLock:
    def test_acquire_then_release(self, lock_in_tmp):
        assert compile_mod.acquire_compile_lock() is True
        assert lock_in_tmp.exists()
        compile_mod.release_compile_lock()
        assert not lock_in_tmp.exists()

    def test_second_acquire_blocked_while_held(self, lock_in_tmp):
        assert compile_mod.acquire_compile_lock() is True
        # A concurrent trigger (this process holds a live lock) must be refused.
        assert compile_mod.acquire_compile_lock() is False
        compile_mod.release_compile_lock()
        # Once released, acquisition works again.
        assert compile_mod.acquire_compile_lock() is True
        compile_mod.release_compile_lock()

    def test_stale_lock_by_age_is_reclaimed(self, lock_in_tmp):
        # A lock older than the TTL is stale even if the PID looks alive.
        lock_in_tmp.write_text(
            json.dumps({"pid": os.getpid(), "started_at": time.time() - (compile_mod.COMPILE_LOCK_TTL_SECONDS + 60)}),
            encoding="utf-8",
        )
        assert compile_mod.acquire_compile_lock() is True
        info = json.loads(lock_in_tmp.read_text(encoding="utf-8"))
        assert info["pid"] == os.getpid()
        compile_mod.release_compile_lock()

    def test_dead_pid_lock_is_reclaimed(self, lock_in_tmp):
        # A fresh lock owned by a dead PID must be reclaimable.
        dead_pid = _find_dead_pid()
        lock_in_tmp.write_text(
            json.dumps({"pid": dead_pid, "started_at": time.time()}),
            encoding="utf-8",
        )
        assert compile_mod.acquire_compile_lock() is True
        compile_mod.release_compile_lock()

    def test_corrupt_lock_is_reclaimed(self, lock_in_tmp):
        lock_in_tmp.write_text("not json", encoding="utf-8")
        assert compile_mod.acquire_compile_lock() is True
        compile_mod.release_compile_lock()

    def test_release_does_not_remove_foreign_lock(self, lock_in_tmp):
        # A lock owned by another live process must not be removed by us.
        other_pid = os.getppid()  # parent process, alive
        lock_in_tmp.write_text(
            json.dumps({"pid": other_pid, "started_at": time.time()}),
            encoding="utf-8",
        )
        compile_mod.release_compile_lock()
        assert lock_in_tmp.exists()


def _find_dead_pid() -> int:
    """Return a PID that is not currently running."""
    for candidate in range(90000, 100000):
        if not compile_mod._pid_alive(candidate):
            return candidate
    return 99999

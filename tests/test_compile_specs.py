"""Tests for spec-to-knowledge compilation helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from llm_memory.compile import _spec_hash


def _make_feature(specs_dir: Path, name: str, files: dict[str, str]) -> Path:
    feature = specs_dir / name
    feature.mkdir(parents=True, exist_ok=True)
    for fname, content in files.items():
        parts = fname.split("/")
        target = feature / Path(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return feature


class TestSpecHash:
    def test_empty_dir_has_stable_hash(self, tmp_path):
        feat = tmp_path / "001-feature"
        feat.mkdir()
        h1 = _spec_hash(feat)
        h2 = _spec_hash(feat)
        assert h1 == h2

    def test_different_content_different_hash(self, tmp_path):
        feat = tmp_path / "001-feature"
        feat.mkdir()
        (feat / "spec.md").write_text("version 1")
        h1 = _spec_hash(feat)
        (feat / "spec.md").write_text("version 2")
        h2 = _spec_hash(feat)
        assert h1 != h2

    def test_adding_file_changes_hash(self, tmp_path):
        feat = tmp_path / "001-feature"
        feat.mkdir()
        (feat / "spec.md").write_text("spec")
        h1 = _spec_hash(feat)
        (feat / "plan.md").write_text("plan")
        h2 = _spec_hash(feat)
        assert h1 != h2

    def test_nested_contract_file_included_in_hash(self, tmp_path):
        feat = tmp_path / "001-feature"
        (feat / "contracts").mkdir(parents=True)
        (feat / "spec.md").write_text("spec")
        h1 = _spec_hash(feat)
        (feat / "contracts" / "api.md").write_text("contract")
        h2 = _spec_hash(feat)
        assert h1 != h2

    def test_hash_is_16_chars(self, tmp_path):
        feat = tmp_path / "001-feature"
        feat.mkdir()
        assert len(_spec_hash(feat)) == 16


class TestSpecCompileSelection:
    """Test which spec features main() would select for compilation."""

    def _pending_specs(
        self, root: Path, state: dict, force_all: bool = False, logs_only: bool = False
    ) -> list[str]:
        """Mirror the selection logic from compile.main() without running the LLM."""
        if logs_only:
            return []
        specs_dir = root / "specs"
        result = []
        if not specs_dir.exists():
            return result
        for feature_dir in sorted(specs_dir.iterdir()):
            if not feature_dir.is_dir() or not (feature_dir / "spec.md").exists():
                continue
            if force_all:
                result.append(feature_dir.name)
            else:
                prev = state.get("specs", {}).get(feature_dir.name, {})
                if not prev or prev.get("hash") != _spec_hash(feature_dir):
                    result.append(feature_dir.name)
        return result

    def test_new_feature_selected(self, tmp_path):
        _make_feature(tmp_path / "specs", "001-alpha", {"spec.md": "# Alpha\n\nDesc."})
        assert self._pending_specs(tmp_path, {}) == ["001-alpha"]

    def test_unchanged_feature_skipped(self, tmp_path):
        feat = _make_feature(tmp_path / "specs", "001-alpha", {"spec.md": "# Alpha\n\nDesc."})
        state = {"specs": {"001-alpha": {"hash": _spec_hash(feat)}}}
        assert self._pending_specs(tmp_path, state) == []

    def test_changed_feature_reselected(self, tmp_path):
        feat = _make_feature(tmp_path / "specs", "001-alpha", {"spec.md": "# Alpha\n\nDesc."})
        state = {"specs": {"001-alpha": {"hash": "stale-hash"}}}
        assert self._pending_specs(tmp_path, state) == ["001-alpha"]

    def test_force_all_reselects_compiled_features(self, tmp_path):
        feat = _make_feature(tmp_path / "specs", "001-alpha", {"spec.md": "# Alpha\n\nDesc."})
        state = {"specs": {"001-alpha": {"hash": _spec_hash(feat)}}}
        assert self._pending_specs(tmp_path, state, force_all=True) == ["001-alpha"]

    def test_feature_without_spec_md_excluded(self, tmp_path):
        feat = tmp_path / "specs" / "001-no-spec"
        feat.mkdir(parents=True)
        (feat / "plan.md").write_text("plan only")
        assert self._pending_specs(tmp_path, {}) == []

    def test_multiple_features_sorted(self, tmp_path):
        for name in ("002-beta", "001-alpha"):
            _make_feature(tmp_path / "specs", name, {"spec.md": f"# {name}"})
        assert self._pending_specs(tmp_path, {}) == ["001-alpha", "002-beta"]

    def test_no_specs_dir_returns_empty(self, tmp_path):
        assert self._pending_specs(tmp_path, {}) == []

    def test_logs_only_skips_all_specs(self, tmp_path):
        _make_feature(tmp_path / "specs", "001-alpha", {"spec.md": "# Alpha"})
        assert self._pending_specs(tmp_path, {}, logs_only=True) == []

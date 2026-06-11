"""Tests for session start context building."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from llm_memory.session_start import _get_active_specs, build_context


@pytest.fixture
def dirs(tmp_path):
    knowledge = tmp_path / "knowledge"
    daily = tmp_path / "daily"
    knowledge.mkdir()
    daily.mkdir()
    return knowledge, daily


class TestBuildContext:
    def test_includes_today_date(self, dirs):
        knowledge, daily = dirs
        context = build_context(knowledge, daily)
        today = datetime.now(timezone.utc).astimezone()
        assert today.strftime("%Y") in context

    def test_empty_kb_placeholder(self, dirs):
        knowledge, daily = dirs
        context = build_context(knowledge, daily)
        assert "empty" in context.lower()
        assert "no articles" in context.lower()

    def test_shows_index_when_present(self, dirs):
        knowledge, daily = dirs
        (knowledge / "index.md").write_text("| [[python-tips]] | Python tips | 2026-06-04 |")
        context = build_context(knowledge, daily)
        assert "python-tips" in context

    def test_shows_recent_daily_log(self, dirs):
        knowledge, daily = dirs
        today = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
        (daily / f"{today}.md").write_text("# Daily Log\n\n## Sessions\n\n- Worked on tests")
        context = build_context(knowledge, daily)
        assert "Worked on tests" in context

    def test_no_log_shows_placeholder(self, dirs):
        knowledge, daily = dirs
        context = build_context(knowledge, daily)
        assert "no recent daily log" in context.lower()

    def test_context_has_three_sections(self, dirs):
        knowledge, daily = dirs
        context = build_context(knowledge, daily)
        assert "## Today" in context
        assert "## Knowledge Base Index" in context
        assert "## Recent Daily Log" in context

    def test_knowledge_articles_listed(self, dirs):
        knowledge, daily = dirs
        (knowledge / "concepts").mkdir()
        (knowledge / "concepts" / "foo.md").write_text("foo")
        (knowledge / "connections").mkdir()
        (knowledge / "connections" / "bar.md").write_text("bar")
        (knowledge / "index.md").write_text("index")
        (knowledge / "log.md").write_text("log")
        context = build_context(knowledge, daily)
        assert "## Knowledge Articles (2 files)" in context
        assert "concepts/foo.md" in context
        assert "connections/bar.md" in context
        assert "log.md" not in context.split("## Knowledge Articles")[1].split("##")[0]

    def test_no_article_list_when_empty(self, dirs):
        knowledge, daily = dirs
        context = build_context(knowledge, daily)
        assert "## Knowledge Articles" not in context

    def test_context_within_char_limit(self, dirs):
        from llm_memory.session_start import MAX_CONTEXT_CHARS
        knowledge, daily = dirs
        # Write an enormous index and log
        (knowledge / "index.md").write_text("x" * 30_000)
        today = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
        (daily / f"{today}.md").write_text("y" * 30_000)
        context = build_context(knowledge, daily)
        assert len(context) <= MAX_CONTEXT_CHARS + 20  # small slack for truncation suffix

    def test_log_capped_at_max_lines(self, dirs):
        from llm_memory.session_start import MAX_LOG_LINES
        knowledge, daily = dirs
        today = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")
        (daily / f"{today}.md").write_text("\n".join(f"line {i}" for i in range(MAX_LOG_LINES + 50)))
        context = build_context(knowledge, daily)
        # The last line should be present but not the first (it was trimmed)
        assert f"line {MAX_LOG_LINES + 49}" in context
        assert "line 0" not in context


class TestGetActiveSpecs:
    def test_no_specs_dir(self, tmp_path):
        assert _get_active_specs(tmp_path) == []

    def test_empty_specs_dir(self, tmp_path):
        (tmp_path / "specs").mkdir()
        assert _get_active_specs(tmp_path) == []

    def test_feature_without_spec_md_ignored(self, tmp_path):
        feat = tmp_path / "specs" / "001-feature"
        feat.mkdir(parents=True)
        (feat / "plan.md").write_text("plan")
        assert _get_active_specs(tmp_path) == []

    def test_basic_spec_parsed(self, tmp_path):
        feat = tmp_path / "specs" / "001-http-pipeline"
        feat.mkdir(parents=True)
        (feat / "spec.md").write_text(
            "# HTTP Pipeline\n\nImplement persistent keep-alive between services.\n"
        )
        specs = _get_active_specs(tmp_path)
        assert len(specs) == 1
        assert specs[0]["name"] == "001-http-pipeline"
        assert specs[0]["title"] == "HTTP Pipeline"
        assert specs[0]["excerpt"] == "Implement persistent keep-alive between services."
        assert specs[0]["has_plan"] is False
        assert specs[0]["has_tasks"] is False

    def test_plan_and_tasks_flags(self, tmp_path):
        feat = tmp_path / "specs" / "001-feature"
        feat.mkdir(parents=True)
        (feat / "spec.md").write_text("# Feature\n\nDetails.")
        (feat / "plan.md").write_text("plan")
        (feat / "tasks.md").write_text("tasks")
        specs = _get_active_specs(tmp_path)
        assert specs[0]["has_plan"] is True
        assert specs[0]["has_tasks"] is True

    def test_multiple_features_sorted(self, tmp_path):
        for name in ("002-beta", "001-alpha"):
            d = tmp_path / "specs" / name
            d.mkdir(parents=True)
            (d / "spec.md").write_text(f"# {name}\n\nDesc.")
        specs = _get_active_specs(tmp_path)
        assert [s["name"] for s in specs] == ["001-alpha", "002-beta"]

    def test_active_specs_in_context(self, dirs, tmp_path):
        knowledge, daily = dirs
        feat = tmp_path / "specs" / "001-pipeline"
        feat.mkdir(parents=True)
        (feat / "spec.md").write_text("# Pipeline Spec\n\nBuild it.")
        (feat / "plan.md").write_text("plan")
        context = build_context(knowledge, daily, root=tmp_path)
        assert "## Active Specs (1 feature)" in context
        assert "001-pipeline" in context
        assert "Pipeline Spec" in context
        assert "[plan]" in context

    def test_no_specs_section_without_root(self, dirs):
        knowledge, daily = dirs
        context = build_context(knowledge, daily)
        assert "## Active Specs" not in context

    def test_no_specs_section_when_dir_empty(self, dirs, tmp_path):
        knowledge, daily = dirs
        (tmp_path / "specs").mkdir()
        context = build_context(knowledge, daily, root=tmp_path)
        assert "## Active Specs" not in context

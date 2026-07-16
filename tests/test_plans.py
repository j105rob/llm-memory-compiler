"""Tests for Cursor plan capture (transcript-attributed, shared-dir-safe)."""

from __future__ import annotations

import json

import pytest

from llm_memory import plans as P

PLAN_TEXT = """---
name: Remove MT metrics
overview: Remove Prometheus observability from message-translator
todos:
  - id: audit
    content: "Verify preserve list: counters stay intact"
    status: completed
  - id: strip
    content: Remove exporter call sites
    status: pending
isProject: false
---

# Remove Message Translator Metrics

## Guiding rule
Remove Prometheus export and the /metrics server.
"""


def _write_plan(plans_dir, name, text=PLAN_TEXT):
    plans_dir.mkdir(parents=True, exist_ok=True)
    p = plans_dir / name
    p.write_text(text, encoding="utf-8")
    return p


class TestExtractPlanRefs:
    def test_finds_multiple_reference_forms(self, tmp_path):
        plans = tmp_path / "plans"
        _write_plan(plans, "alpha_1111aaaa.plan.md")
        _write_plan(plans, "beta_2222bbbb.plan.md")
        text = (
            f'<code_selection path="file://{plans}/alpha_1111aaaa.plan.md">\n'
            "also see .cursor/plans/beta_2222bbbb.plan.md here"
        )
        refs = P.extract_plan_refs(text, plans)
        assert [r.name for r in refs] == ["alpha_1111aaaa.plan.md", "beta_2222bbbb.plan.md"]

    def test_urldecodes_filename(self, tmp_path):
        plans = tmp_path / "plans"
        _write_plan(plans, "lz_server_origin=event_5555.plan.md")
        text = ".cursor/plans/lz_server_origin%3Devent_5555.plan.md"
        refs = P.extract_plan_refs(text, plans)
        assert [r.name for r in refs] == ["lz_server_origin=event_5555.plan.md"]

    def test_dedups_repeated_reference(self, tmp_path):
        plans = tmp_path / "plans"
        _write_plan(plans, "a_1.plan.md")
        text = ".cursor/plans/a_1.plan.md and again .cursor/plans/a_1.plan.md"
        refs = P.extract_plan_refs(text, plans)
        assert len(refs) == 1

    def test_skips_nonexistent(self, tmp_path):
        plans = tmp_path / "plans"
        plans.mkdir()
        text = ".cursor/plans/ghost_0000.plan.md"
        assert P.extract_plan_refs(text, plans) == []

    def test_rejects_path_traversal(self, tmp_path):
        plans = tmp_path / "plans"
        plans.mkdir()
        secret = tmp_path / "secret.plan.md"
        secret.write_text("top secret", encoding="utf-8")
        text = ".cursor/plans/../secret.plan.md"
        assert P.extract_plan_refs(text, plans) == []


class TestParsePlan:
    def test_parses_frontmatter_and_todos(self, tmp_path):
        p = _write_plan(tmp_path / "plans", "x_1.plan.md")
        plan = P.parse_plan(p)
        assert plan["name"] == "Remove MT metrics"
        assert "Prometheus" in plan["overview"]
        assert plan["isProject"] is False
        assert len(plan["todos"]) == 2
        assert plan["todos"][0]["status"] == "completed"
        assert plan["todos"][0]["content"] == "Verify preserve list: counters stay intact"
        assert "Guiding rule" in plan["body"]

    def test_no_frontmatter_falls_back_to_filename(self, tmp_path):
        plans = tmp_path / "plans"
        p = _write_plan(plans, "my_plan_9.plan.md", text="# Just a body, no frontmatter\n")
        plan = P.parse_plan(p)
        assert plan["name"] == "my_plan_9"
        assert plan["todos"] == []
        assert "Just a body" in plan["body"]


class TestRenderPlanEntry:
    def test_renders_checkboxes_and_source(self, tmp_path):
        plan = P.parse_plan(_write_plan(tmp_path / "plans", "x_1.plan.md"))
        entry = P.render_plan_entry(plan, "x_1.plan.md")
        assert "~/.cursor/plans/x_1.plan.md" in entry
        assert "- [x] Verify preserve list" in entry
        assert "- [ ] Remove exporter call sites" in entry

    def test_truncates_long_body(self, tmp_path):
        long_body = "---\nname: Big\n---\n\n" + ("x" * (P.MAX_PLAN_BODY_CHARS + 500))
        plan = P.parse_plan(_write_plan(tmp_path / "plans", "big_1.plan.md", text=long_body))
        entry = P.render_plan_entry(plan, "big_1.plan.md")
        assert "_(plan body truncated)_" in entry


class TestCaptureSessionPlans:
    def test_appends_new_plan_and_records_state(self, tmp_path):
        plans = tmp_path / "plans"
        _write_plan(plans, "p_1.plan.md")
        daily = tmp_path / "daily"
        state = tmp_path / "plans-state.json"
        text = ".cursor/plans/p_1.plan.md"

        captured = P.capture_session_plans(
            text, plans_dir=plans, daily_dir=daily, state_file=state, session_id="s1"
        )
        assert captured == ["Remove MT metrics"]

        logs = list(daily.glob("*.md"))
        assert len(logs) == 1
        content = logs[0].read_text(encoding="utf-8")
        assert "### Plan: Remove MT metrics" in content
        assert "- [x] Verify preserve list" in content

        saved = json.loads(state.read_text(encoding="utf-8"))
        assert "p_1.plan.md" in saved["plans"]
        assert saved["plans"]["p_1.plan.md"]["session_id"] == "s1"

    def test_unchanged_plan_not_recaptured(self, tmp_path):
        plans = tmp_path / "plans"
        _write_plan(plans, "p_1.plan.md")
        daily = tmp_path / "daily"
        state = tmp_path / "plans-state.json"
        text = ".cursor/plans/p_1.plan.md"

        first = P.capture_session_plans(
            text, plans_dir=plans, daily_dir=daily, state_file=state, session_id="s1"
        )
        second = P.capture_session_plans(
            text, plans_dir=plans, daily_dir=daily, state_file=state, session_id="s2"
        )
        assert first == ["Remove MT metrics"]
        assert second == []  # same content hash → skipped
        # Only one Plan section total.
        content = next(daily.glob("*.md")).read_text(encoding="utf-8")
        assert content.count("### Plan: Remove MT metrics") == 1

    def test_changed_plan_is_recaptured(self, tmp_path):
        plans = tmp_path / "plans"
        _write_plan(plans, "p_1.plan.md")
        daily = tmp_path / "daily"
        state = tmp_path / "plans-state.json"
        text = ".cursor/plans/p_1.plan.md"

        P.capture_session_plans(text, plans_dir=plans, daily_dir=daily, state_file=state, session_id="s1")
        # Progress a todo → content hash changes.
        _write_plan(plans, "p_1.plan.md", text=PLAN_TEXT.replace("status: pending", "status: completed"))
        again = P.capture_session_plans(text, plans_dir=plans, daily_dir=daily, state_file=state, session_id="s2")
        assert again == ["Remove MT metrics"]

    def test_no_refs_is_noop(self, tmp_path):
        plans = tmp_path / "plans"
        plans.mkdir()
        daily = tmp_path / "daily"
        state = tmp_path / "plans-state.json"
        captured = P.capture_session_plans(
            "no plans here", plans_dir=plans, daily_dir=daily, state_file=state, session_id="s1"
        )
        assert captured == []
        assert not state.exists()
        assert not daily.exists()

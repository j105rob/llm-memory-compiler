"""Tests for the plan-filename cross-reference in flush session entries."""

from __future__ import annotations

from llm_memory import flush as F


class TestParsePlansArg:
    def test_single_plan(self):
        argv = ["flush", "ctx.md", "sid", "--plans", "a_1.plan.md"]
        assert F._parse_plans_arg(argv) == ["a_1.plan.md"]

    def test_multiple_plans(self):
        argv = ["flush", "ctx.md", "sid", "--plans", "a.plan.md,b.plan.md"]
        assert F._parse_plans_arg(argv) == ["a.plan.md", "b.plan.md"]

    def test_strips_and_drops_empties(self):
        argv = ["flush", "ctx.md", "sid", "--plans", " a.plan.md , ,b.plan.md "]
        assert F._parse_plans_arg(argv) == ["a.plan.md", "b.plan.md"]

    def test_absent_returns_empty(self):
        assert F._parse_plans_arg(["flush", "ctx.md", "sid"]) == []

    def test_flag_without_value_returns_empty(self):
        assert F._parse_plans_arg(["flush", "ctx.md", "sid", "--plans"]) == []


class TestPlansFooter:
    def test_empty_is_no_footer(self):
        assert F._plans_footer([]) == ""

    def test_footer_lists_filenames_as_code(self):
        footer = F._plans_footer(["lz_server_re-tasking_24d92e14.plan.md"])
        assert footer.startswith("\n\n**Cursor plan(s) referenced:**")
        assert "`lz_server_re-tasking_24d92e14.plan.md`" in footer

    def test_footer_joins_multiple(self):
        footer = F._plans_footer(["a.plan.md", "b.plan.md"])
        assert "`a.plan.md`, `b.plan.md`" in footer

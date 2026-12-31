"""Tests that flush/compile prompts instruct the model to preserve Q&A knowledge."""

from __future__ import annotations

import asyncio

import pytest

import llm_memory.compile as compile_mod
import llm_memory.flush as flush_mod
import llm_memory.providers as providers_mod


class _CapturingProvider:
    """Fake provider that records the prompt it was called with."""

    def __init__(self, response: str = ""):
        self.prompt = None
        self._response = response

    async def call(self, prompt, *, allowed_tools, max_turns, cwd, use_code_preset=False):
        self.prompt = prompt
        return self._response, 0.0


class TestFlushPrompt:
    def test_prompt_preserves_ask_mode_qa(self, monkeypatch):
        fake = _CapturingProvider(response="FLUSH_OK")
        monkeypatch.setattr(providers_mod, "get_provider", lambda: fake)

        asyncio.run(flush_mod.run_flush("some conversation", flush_mod.Path(".")))

        assert fake.prompt is not None
        p = fake.prompt.lower()
        # The model must be told investigative/ask-mode Q&A is worth saving.
        assert "ask-mode" in p
        assert "worth saving" in p
        assert "q:" in p and "a:" in p
        # And it must still be able to skip genuinely empty sessions.
        assert "flush_ok" in p


class TestCompilePrompt:
    def test_prompt_includes_qa_category(self, tmp_path, monkeypatch):
        agents = tmp_path / "AGENTS.md"
        agents.write_text("# schema\n", encoding="utf-8")
        log = tmp_path / "2026-07-15.md"
        log.write_text("# Daily Log\n\n### Session\n\nQ: how? A: like this.\n", encoding="utf-8")

        qa_dir = tmp_path / "knowledge" / "qa"
        monkeypatch.setattr(compile_mod, "AGENTS_FILE", agents)
        monkeypatch.setattr(compile_mod, "QA_DIR", qa_dir)
        monkeypatch.setattr(compile_mod, "CONCEPTS_DIR", tmp_path / "knowledge" / "concepts")
        monkeypatch.setattr(compile_mod, "CONNECTIONS_DIR", tmp_path / "knowledge" / "connections")
        monkeypatch.setattr(compile_mod, "read_wiki_index", lambda: "IDX")
        monkeypatch.setattr(compile_mod, "list_wiki_articles", lambda: [])
        monkeypatch.setattr(compile_mod, "save_state", lambda state: None)
        monkeypatch.setattr(compile_mod, "file_hash", lambda path: "deadbeef")

        fake = _CapturingProvider(response="")
        monkeypatch.setattr(providers_mod, "get_provider", lambda: fake)

        asyncio.run(compile_mod.compile_daily_log(log, {}))

        assert fake.prompt is not None
        # The compiler must be told to create qa/ articles and where to write them.
        assert "knowledge/qa/" in fake.prompt
        assert "Q&A" in fake.prompt
        assert str(qa_dir) in fake.prompt

    def test_prompt_includes_plans_category(self, tmp_path, monkeypatch):
        agents = tmp_path / "AGENTS.md"
        agents.write_text("# schema\n", encoding="utf-8")
        log = tmp_path / "2026-07-16.md"
        log.write_text("# Daily Log\n\n### Plan: Do X\n\n**Todos:**\n- [ ] a\n", encoding="utf-8")

        plans_dir = tmp_path / "knowledge" / "plans"
        monkeypatch.setattr(compile_mod, "AGENTS_FILE", agents)
        monkeypatch.setattr(compile_mod, "PLANS_DIR", plans_dir)
        monkeypatch.setattr(compile_mod, "QA_DIR", tmp_path / "knowledge" / "qa")
        monkeypatch.setattr(compile_mod, "CONCEPTS_DIR", tmp_path / "knowledge" / "concepts")
        monkeypatch.setattr(compile_mod, "CONNECTIONS_DIR", tmp_path / "knowledge" / "connections")
        monkeypatch.setattr(compile_mod, "read_wiki_index", lambda: "IDX")
        monkeypatch.setattr(compile_mod, "list_wiki_articles", lambda: [])
        monkeypatch.setattr(compile_mod, "save_state", lambda state: None)
        monkeypatch.setattr(compile_mod, "file_hash", lambda path: "deadbeef")
        fake = _CapturingProvider(response="")
        monkeypatch.setattr(providers_mod, "get_provider", lambda: fake)

        asyncio.run(compile_mod.compile_daily_log(log, {}))

        assert fake.prompt is not None
        assert "knowledge/plans/" in fake.prompt
        assert "### Plan:" in fake.prompt
        assert str(plans_dir) in fake.prompt
        assert plans_dir.is_dir()  # ensured before compile

    def test_qa_dir_created_during_compile(self, tmp_path, monkeypatch):
        agents = tmp_path / "AGENTS.md"
        agents.write_text("# schema\n", encoding="utf-8")
        log = tmp_path / "2026-07-15.md"
        log.write_text("# Daily Log\n", encoding="utf-8")

        qa_dir = tmp_path / "knowledge" / "qa"
        monkeypatch.setattr(compile_mod, "AGENTS_FILE", agents)
        monkeypatch.setattr(compile_mod, "QA_DIR", qa_dir)
        monkeypatch.setattr(compile_mod, "CONCEPTS_DIR", tmp_path / "knowledge" / "concepts")
        monkeypatch.setattr(compile_mod, "CONNECTIONS_DIR", tmp_path / "knowledge" / "connections")
        monkeypatch.setattr(compile_mod, "read_wiki_index", lambda: "IDX")
        monkeypatch.setattr(compile_mod, "list_wiki_articles", lambda: [])
        monkeypatch.setattr(compile_mod, "save_state", lambda state: None)
        monkeypatch.setattr(compile_mod, "file_hash", lambda path: "deadbeef")
        monkeypatch.setattr(providers_mod, "get_provider", lambda: _CapturingProvider())

        asyncio.run(compile_mod.compile_daily_log(log, {}))

        assert qa_dir.is_dir()


def _isolate(compile_mod, tmp_path, monkeypatch, saved):
    agents = tmp_path / "AGENTS.md"
    agents.write_text("# schema\n", encoding="utf-8")
    knowledge = tmp_path / "knowledge"
    monkeypatch.setattr(compile_mod, "AGENTS_FILE", agents)
    monkeypatch.setattr(compile_mod, "KNOWLEDGE_DIR", knowledge)
    for name in ("QA_DIR", "PLANS_DIR", "CONCEPTS_DIR", "CONNECTIONS_DIR"):
        monkeypatch.setattr(compile_mod, name, knowledge / name.lower().removesuffix("_dir"))
    monkeypatch.setattr(compile_mod, "read_wiki_index", lambda: "IDX")
    monkeypatch.setattr(compile_mod, "save_state", lambda state: saved.append(dict(state)))
    monkeypatch.setattr(compile_mod, "file_hash", lambda path: "deadbeef")
    log = tmp_path / "2026-07-17.md"
    log.write_text("# Daily Log\n", encoding="utf-8")
    return log


class TestCompileRun:
    def test_prompt_carries_the_index_not_every_article(self, tmp_path, monkeypatch):
        saved: list = []
        log = _isolate(compile_mod, tmp_path, monkeypatch, saved)
        article = tmp_path / "knowledge" / "concepts" / "big.md"
        article.parent.mkdir(parents=True)
        article.write_text("UNIQUE-ARTICLE-BODY", encoding="utf-8")
        monkeypatch.setattr(compile_mod, "list_wiki_articles", lambda: [article])
        fake = _CapturingProvider()
        monkeypatch.setattr(providers_mod, "get_provider", lambda: fake)

        asyncio.run(compile_mod.compile_daily_log(log, {}))

        assert "UNIQUE-ARTICLE-BODY" not in fake.prompt
        assert "IDX" in fake.prompt
        assert "Always use absolute paths" in fake.prompt
        assert "There is no shell" in fake.prompt

    def test_an_unfinished_run_counts_its_cost_but_is_not_recorded(self, tmp_path, monkeypatch, capsys):
        from llm_memory.providers.base import RunIncomplete

        saved: list = []
        log = _isolate(compile_mod, tmp_path, monkeypatch, saved)

        class _StopsAtLimit:
            async def call(self, prompt, *, allowed_tools, max_turns, cwd, use_code_preset=False):
                raise RunIncomplete("error_max_turns", turns=max_turns, cost=6.25)

        monkeypatch.setattr(providers_mod, "get_provider", lambda: _StopsAtLimit())

        cost = asyncio.run(compile_mod.compile_daily_log(log, {}))

        assert cost == 6.25
        assert saved == []
        assert "Incomplete: stopped before finishing: error_max_turns" in capsys.readouterr().out

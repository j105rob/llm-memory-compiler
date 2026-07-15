"""Test that the claude-agent provider surfaces CLI stderr on failure."""

from __future__ import annotations

import asyncio

import pytest

from llm_memory.providers.claude_agent import ClaudeAgentProvider


def test_stderr_is_included_in_error(monkeypatch):
    import claude_agent_sdk

    async def fake_query(*, prompt, options):
        # Emulate the CLI writing a real diagnostic to stderr, then failing
        # the way the SDK does ("Command failed with exit code 1").
        options.stderr("error: model 'claude-bogus' not found")
        raise Exception("Command failed with exit code 1")
        yield  # pragma: no cover - makes this an async generator

    monkeypatch.setattr(claude_agent_sdk, "query", fake_query)

    with pytest.raises(RuntimeError) as exc:
        asyncio.run(
            ClaudeAgentProvider().call(
                "hi", allowed_tools=[], max_turns=1, cwd="."
            )
        )

    msg = str(exc.value)
    assert "CLI stderr:" in msg
    assert "model 'claude-bogus' not found" in msg


def test_no_stderr_reraises_original(monkeypatch):
    import claude_agent_sdk

    async def fake_query(*, prompt, options):
        raise Exception("boom with no stderr")
        yield  # pragma: no cover

    monkeypatch.setattr(claude_agent_sdk, "query", fake_query)

    with pytest.raises(Exception) as exc:
        asyncio.run(
            ClaudeAgentProvider().call(
                "hi", allowed_tools=[], max_turns=1, cwd="."
            )
        )
    assert "boom with no stderr" in str(exc.value)

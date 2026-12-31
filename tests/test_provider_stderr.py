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


def _result(**overrides):
    from claude_agent_sdk import ResultMessage

    fields = dict(
        subtype="error_max_turns", duration_ms=1, duration_api_ms=1, is_error=True,
        num_turns=30, session_id="s", total_cost_usd=7.5,
    )
    fields.update(overrides)
    return ResultMessage(**fields)


def test_turn_limit_is_reported_with_its_cost(monkeypatch):
    """The CLI sends its result, then exits 1: the reason and the spend must survive."""
    import claude_agent_sdk

    from llm_memory.providers.base import RunIncomplete

    async def fake_query(*, prompt, options):
        yield _result()
        raise Exception("Command failed with exit code 1")

    monkeypatch.setattr(claude_agent_sdk, "query", fake_query)

    with pytest.raises(RunIncomplete) as exc:
        asyncio.run(ClaudeAgentProvider().call("hi", allowed_tools=[], max_turns=30, cwd="."))

    assert exc.value.reason == "error_max_turns"
    assert exc.value.turns == 30
    assert exc.value.cost == 7.5
    assert "error_max_turns after 30 turns" in str(exc.value)


def test_file_work_has_no_shell(monkeypatch):
    import claude_agent_sdk

    seen = {}

    async def fake_query(*, prompt, options):
        seen["disallowed"] = options.disallowed_tools
        yield _result(subtype="success", is_error=False, total_cost_usd=1.0)

    monkeypatch.setattr(claude_agent_sdk, "query", fake_query)

    _, cost = asyncio.run(
        ClaudeAgentProvider().call("hi", allowed_tools=["Read"], max_turns=5, cwd=".", use_code_preset=True)
    )
    assert cost == 1.0
    assert "Bash" in seen["disallowed"]

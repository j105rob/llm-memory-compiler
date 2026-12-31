"""LLM provider wrapping the claude-agent-sdk."""

from llm_memory.providers.base import LLMProvider, RunIncomplete


class ClaudeAgentProvider(LLMProvider):
    async def call(
        self,
        prompt: str,
        *,
        allowed_tools: list[str],
        max_turns: int,
        cwd: str,
        use_code_preset: bool = False,
    ) -> tuple[str, float]:
        from claude_agent_sdk import (
            AssistantMessage,
            ClaudeAgentOptions,
            ResultMessage,
            TextBlock,
            query,
        )

        from llm_memory.config import MODEL

        # Capture CLI stderr so opaque "Command failed with exit code 1" errors
        # carry the underlying diagnostics instead of "Check stderr output for details".
        stderr_lines: list[str] = []

        def _capture_stderr(line: str) -> None:
            stderr_lines.append(line)

        opts: dict = {
            "cwd": cwd,
            "allowed_tools": allowed_tools,
            "max_turns": max_turns,
            "model": MODEL,
            "stderr": _capture_stderr,
        }
        if use_code_preset:
            opts["system_prompt"] = {"type": "preset", "preset": "claude_code"}
            opts["permission_mode"] = "acceptEdits"
            # File work needs no shell; a refused shell command only burns a turn.
            opts["disallowed_tools"] = ["Bash"]

        text = ""
        cost = 0.0
        result: ResultMessage | None = None

        try:
            async for message in query(prompt=prompt, options=ClaudeAgentOptions(**opts)):
                if isinstance(message, AssistantMessage):
                    for block in message.content:
                        if isinstance(block, TextBlock):
                            text += block.text
                elif isinstance(message, ResultMessage):
                    result = message
                    cost = message.total_cost_usd or 0.0
        except Exception as e:
            # The CLI reports why it stopped, such as error_max_turns, in its result
            # message and then exits 1, which the SDK turns into an opaque failure.
            if result is not None and result.is_error:
                raise RunIncomplete(result.subtype, turns=result.num_turns, cost=cost) from e
            captured = "\n".join(stderr_lines).strip()
            if captured:
                # Keep the last ~2000 chars of stderr — enough to see the real cause.
                raise RuntimeError(f"{e}\nCLI stderr:\n{captured[-2000:]}") from e
            raise

        if result is not None and result.is_error:
            raise RunIncomplete(result.subtype, turns=result.num_turns, cost=cost)

        return text, cost

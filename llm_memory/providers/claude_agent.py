"""LLM provider wrapping the claude-agent-sdk."""

from llm_memory.providers.base import LLMProvider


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

        text = ""
        cost = 0.0

        try:
            async for message in query(prompt=prompt, options=ClaudeAgentOptions(**opts)):
                if isinstance(message, AssistantMessage):
                    for block in message.content:
                        if isinstance(block, TextBlock):
                            text += block.text
                elif isinstance(message, ResultMessage):
                    cost = message.total_cost_usd or 0.0
        except Exception as e:
            captured = "\n".join(stderr_lines).strip()
            if captured:
                # Keep the last ~2000 chars of stderr — enough to see the real cause.
                raise RuntimeError(f"{e}\nCLI stderr:\n{captured[-2000:]}") from e
            raise

        return text, cost

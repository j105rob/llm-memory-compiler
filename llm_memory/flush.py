"""Memory flush agent - extracts important knowledge from conversation context.

Spawned by session-end or pre-compact hooks as a background process. Reads
pre-extracted conversation context from a .md file, uses the LLM to decide
what's worth saving, and appends the result to today's daily log.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path


def _setup_logging(log_file: Path) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    from llm_memory.utils import rotate_log
    rotate_log(log_file)
    logging.basicConfig(
        filename=str(log_file),
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


COMPILE_AFTER_HOUR = 18


def _parse_plans_arg(argv: list[str]) -> list[str]:
    """Extract the optional `--plans a.plan.md,b.plan.md` value from argv."""
    if "--plans" in argv:
        i = argv.index("--plans")
        if i + 1 < len(argv):
            return [p.strip() for p in argv[i + 1].split(",") if p.strip()]
    return []


def _plans_footer(plan_files: list[str]) -> str:
    """A deterministic footer listing Cursor plan files referenced this session,
    so the conversation-summary entry cross-links to the plan by exact filename."""
    if not plan_files:
        return ""
    refs = ", ".join(f"`{name}`" for name in plan_files)
    return f"\n\n**Cursor plan(s) referenced:** {refs}"


def load_flush_state(state_file: Path) -> dict:
    if state_file.exists():
        try:
            return json.loads(state_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def save_flush_state(state_file: Path, state: dict) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(state), encoding="utf-8")


def append_to_daily_log(daily_dir: Path, content: str, section: str = "Session") -> None:
    today = datetime.now(timezone.utc).astimezone()
    log_path = daily_dir / f"{today.strftime('%Y-%m-%d')}.md"

    if not log_path.exists():
        daily_dir.mkdir(parents=True, exist_ok=True)
        log_path.write_text(
            f"# Daily Log: {today.strftime('%Y-%m-%d')}\n\n## Sessions\n\n## Memory Maintenance\n\n",
            encoding="utf-8",
        )

    time_str = today.strftime("%H:%M")
    entry = f"### {section} ({time_str})\n\n{content}\n\n"

    with open(log_path, "a", encoding="utf-8") as f:
        f.write(entry)


async def run_flush(context: str, root: Path) -> str:
    # Recursion prevention: mark this process (and any agent/CLI subprocess it
    # spawns) as flush-invoked so lmc hooks fired during the flush no-op. Set
    # here — before the provider imports/spawns the agent — rather than at
    # import time, so importing this module for its helpers has no side effect.
    os.environ["CLAUDE_INVOKED_BY"] = "memory_flush"

    from llm_memory.providers import get_provider

    prompt = f"""Review the conversation context below and respond with a concise summary
of important items that should be preserved in the daily log.
Do NOT use any tools — just return plain text.

Format your response as a structured daily log entry with these sections:

**Context:** [One line about what the user was working on]

**Key Exchanges:**
- [Important Q&A or discussions]

**Decisions Made:**
- [Any decisions with rationale]

**Lessons Learned:**
- [Gotchas, patterns, or insights discovered]

**Action Items:**
- [Follow-ups or TODOs mentioned]

IMPORTANT — preserve investigative and ask-mode sessions:
- A session where the user ASKED how something works and got a substantive answer
  IS worth saving, even if no code changed. Questions reveal what is non-obvious
  about the codebase, and their answers are exactly what the knowledge base exists
  to capture. Record these under **Key Exchanges** in `Q:` / `A:` form.
- When in doubt, prefer saving. Only return FLUSH_OK when the session genuinely
  contains no reusable knowledge.

Skip only content that is truly throwaway:
- Routine tool calls or file reads with no conclusion drawn from them
- Pure clarification exchanges that reached no answer ("which file?" → "that one")
- Greetings, acknowledgements, or aborted requests with no substance

Only include sections that have actual content. If — and only if — the session
contains no reusable knowledge or answered question, respond with exactly: FLUSH_OK

## Conversation Context

{context}"""

    provider = get_provider()
    response = ""

    try:
        response, _ = await provider.call(
            prompt,
            allowed_tools=[],
            max_turns=2,
            cwd=str(root),
        )
    except Exception as e:
        import traceback
        logging.error("Provider error: %s\n%s", e, traceback.format_exc())
        response = f"FLUSH_ERROR: {type(e).__name__}: {e}"

    return response


def maybe_trigger_compilation(root: Path, daily_dir: Path, state_dir: Path) -> None:
    """Spawn lmc compile in the background if any daily log needs compiling.

    Prior-day logs are compiled unconditionally — they are complete.
    Today's log is only compiled after COMPILE_AFTER_HOUR so we don't
    compile a partial day while sessions are still ongoing.
    """
    import subprocess as _sp
    from hashlib import sha256

    if not daily_dir.exists():
        return

    now = datetime.now(timezone.utc).astimezone()
    today = now.strftime("%Y-%m-%d")

    compile_state_file = state_dir / "state.json"
    ingested: dict = {}
    if compile_state_file.exists():
        try:
            ingested = json.loads(compile_state_file.read_text(encoding="utf-8")).get("ingested", {})
        except (json.JSONDecodeError, OSError):
            pass

    needs_compile = False
    for log_file in sorted(daily_dir.glob("*.md")):
        log_date = log_file.stem  # "2026-06-04"

        # Hold off on today's log until after COMPILE_AFTER_HOUR
        if log_date == today and now.hour < COMPILE_AFTER_HOUR:
            continue

        # Skip if already compiled with the same content
        log_name = log_file.name
        if log_name in ingested:
            current_hash = sha256(log_file.read_bytes()).hexdigest()[:16]
            if ingested[log_name].get("hash") == current_hash:
                continue

        needs_compile = True
        logging.info("Uncompiled log found: %s — triggering compile", log_name)
        break

    if not needs_compile:
        return

    from llm_memory.config import lmc_cmd
    cmd = [*lmc_cmd(), "compile"]

    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = _sp.CREATE_NEW_PROCESS_GROUP | _sp.DETACHED_PROCESS
    else:
        kwargs["start_new_session"] = True

    try:
        compile_log = state_dir / "compile.log"
        compile_log.parent.mkdir(parents=True, exist_ok=True)
        log_handle = open(str(compile_log), "a")
        _sp.Popen(cmd, stdout=log_handle, stderr=_sp.STDOUT, cwd=str(root), **kwargs)
    except Exception as e:
        logging.error("Failed to spawn compile: %s", e)


def main() -> None:
    if len(sys.argv) < 3:
        print(f"Usage: {sys.argv[0]} <context_file.md> <session_id>", file=sys.stderr)
        sys.exit(1)

    context_file = Path(sys.argv[1])
    session_id = sys.argv[2]
    plan_files = _parse_plans_arg(sys.argv)

    # Import config after setting up logging path
    from llm_memory.config import (
        DAILY_DIR,
        FLUSH_LOG_FILE,
        LAST_FLUSH_FILE,
        ROOT_DIR,
        STATE_DIR,
    )

    _setup_logging(FLUSH_LOG_FILE)
    logging.info("flush started for session %s, context: %s", session_id, context_file)

    if not context_file.exists():
        logging.error("Context file not found: %s", context_file)
        return

    state = load_flush_state(LAST_FLUSH_FILE)
    if (
        state.get("session_id") == session_id
        and time.time() - state.get("timestamp", 0) < 60
    ):
        logging.info("Skipping duplicate flush for session %s", session_id)
        context_file.unlink(missing_ok=True)
        return

    context = context_file.read_text(encoding="utf-8").strip()
    if not context:
        logging.info("Context file is empty, skipping")
        context_file.unlink(missing_ok=True)
        return

    context_chars = len(context)
    logging.info("Flushing session %s: %d chars", session_id, context_chars)

    response = asyncio.run(run_flush(context, ROOT_DIR))

    if "FLUSH_OK" in response:
        logging.info("Result: FLUSH_OK (context: %d chars)", context_chars)
        append_to_daily_log(
            DAILY_DIR,
            f"FLUSH_OK - Nothing worth saving from this session "
            f"(context extracted: {context_chars} chars)",
            "Memory Flush",
        )
    elif "FLUSH_ERROR" in response:
        logging.error("Result: %s", response)
        append_to_daily_log(DAILY_DIR, response, "Memory Flush")
    else:
        response = response + _plans_footer(plan_files)
        logging.info("Result: saved to daily log (%d chars)", len(response))
        append_to_daily_log(DAILY_DIR, response, "Session")

    save_flush_state(LAST_FLUSH_FILE, {"session_id": session_id, "timestamp": time.time()})
    context_file.unlink(missing_ok=True)
    maybe_trigger_compilation(ROOT_DIR, DAILY_DIR, STATE_DIR)
    logging.info("Flush complete for session %s", session_id)


if __name__ == "__main__":
    main()

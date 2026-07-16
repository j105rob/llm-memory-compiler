"""SessionStart hook - injects knowledge base context into every conversation."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

MAX_CONTEXT_CHARS = 20_000
MAX_LOG_LINES = 30


def build_context(knowledge_dir: Path, daily_dir: Path) -> str:
    parts = []

    today = datetime.now(timezone.utc).astimezone()
    parts.append(f"## Today\n{today.strftime('%A, %B %d, %Y')}")

    index_file = knowledge_dir / "index.md"
    if index_file.exists():
        index_content = index_file.read_text(encoding="utf-8")
        parts.append(f"## Knowledge Base Index\n\n{index_content}")
    else:
        parts.append("## Knowledge Base Index\n\n(empty - no articles compiled yet)")

    article_files = sorted(
        p for p in knowledge_dir.rglob("*.md")
        if p.name != "index.md" and p.parent != knowledge_dir
    ) if knowledge_dir.exists() else []
    if article_files:
        file_list = "\n".join(
            f"- {p.relative_to(knowledge_dir)}" for p in article_files
        )
        parts.append(f"## Knowledge Articles ({len(article_files)} files)\n\n{file_list}")

    recent_log = _get_recent_log(daily_dir, today)
    parts.append(f"## Recent Daily Log\n\n{recent_log}")

    # Visible banner prepended to the injected context. Cursor's sessionStart
    # hook has no user-message channel, so this is the only way to signal what
    # LMC loaded; the agent will typically surface or act on it.
    parts.insert(0, _load_banner(len(article_files)))

    context = "\n\n---\n\n".join(parts)

    if len(context) > MAX_CONTEXT_CHARS:
        context = context[:MAX_CONTEXT_CHARS] + "\n\n...(truncated)"

    return context


def _load_banner(article_count: int) -> str:
    """One-line notice describing what LMC injected, shown at the top of context."""
    if article_count:
        what = f"{article_count} knowledge article{'s' if article_count != 1 else ''} (index + file list) and the recent daily log"
    else:
        what = "the recent daily log (no compiled articles yet)"
    return (
        f"> 📚 **LMC** loaded this project's knowledge base into context: {what}. "
        "Ask me to open any article by name for deeper detail."
    )


def _get_recent_log(daily_dir: Path, today: datetime) -> str:
    for offset in range(2):
        date = today - timedelta(days=offset)
        log_path = daily_dir / f"{date.strftime('%Y-%m-%d')}.md"
        if log_path.exists():
            lines = log_path.read_text(encoding="utf-8").splitlines()
            recent = lines[-MAX_LOG_LINES:] if len(lines) > MAX_LOG_LINES else lines
            return "\n".join(recent)
    return "(no recent daily log)"


def main() -> None:
    from llm_memory.config import DAILY_DIR, KNOWLEDGE_DIR

    context = build_context(KNOWLEDGE_DIR, DAILY_DIR)

    output = {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": context,
        }
    }

    print(json.dumps(output))


if __name__ == "__main__":
    main()

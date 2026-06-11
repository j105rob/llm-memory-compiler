"""SessionStart hook - injects knowledge base context into every conversation."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

MAX_CONTEXT_CHARS = 20_000
MAX_LOG_LINES = 30


def build_context(knowledge_dir: Path, daily_dir: Path, root: Path | None = None) -> str:
    parts = []

    today = datetime.now(timezone.utc).astimezone()
    parts.append(f"## Today\n{today.strftime('%A, %B %d, %Y')}")

    if root is not None:
        specs = _get_active_specs(root)
        if specs:
            lines = []
            for s in specs:
                flags = []
                if s["has_plan"]:
                    flags.append("plan")
                if s["has_tasks"]:
                    flags.append("tasks")
                status = f"  [{', '.join(flags)}]" if flags else ""
                lines.append(f"**{s['name']}** — {s['title']}{status}")
                if s["excerpt"]:
                    lines.append(f"  {s['excerpt']}")
            parts.append(
                f"## Active Specs ({len(specs)} feature{'s' if len(specs) != 1 else ''})\n\n"
                + "\n".join(lines)
            )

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

    context = "\n\n---\n\n".join(parts)

    if len(context) > MAX_CONTEXT_CHARS:
        context = context[:MAX_CONTEXT_CHARS] + "\n\n...(truncated)"

    return context


def _get_active_specs(root: Path) -> list[dict]:
    """Return spec summaries from ./specs/<feature>/ directories."""
    specs_dir = root / "specs"
    if not specs_dir.exists():
        return []

    results = []
    for feature_dir in sorted(specs_dir.iterdir()):
        if not feature_dir.is_dir():
            continue
        spec_file = feature_dir / "spec.md"
        if not spec_file.exists():
            continue

        lines = spec_file.read_text(encoding="utf-8").splitlines()
        title = next(
            (ln.lstrip("#").strip() for ln in lines if ln.startswith("#")),
            feature_dir.name,
        )
        excerpt = next(
            (ln.strip() for ln in lines if ln.strip() and not ln.startswith("#")),
            "",
        )
        results.append({
            "name": feature_dir.name,
            "title": title,
            "excerpt": excerpt,
            "has_plan": (feature_dir / "plan.md").exists(),
            "has_tasks": (feature_dir / "tasks.md").exists(),
        })

    return results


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
    from llm_memory.config import DAILY_DIR, KNOWLEDGE_DIR, ROOT_DIR

    context = build_context(KNOWLEDGE_DIR, DAILY_DIR, ROOT_DIR)

    output = {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": context,
        }
    }

    print(json.dumps(output))


if __name__ == "__main__":
    main()

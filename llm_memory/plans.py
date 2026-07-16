"""Capture Cursor plan-mode plans into the daily log.

Cursor stores every project's plans together in a single shared directory
(~/.cursor/plans/<slug>_<hash>.plan.md), with no workspace field to say which
project a plan belongs to. We therefore never attribute plans from that dir's
contents. Instead, a plan is attributed to a project only when the project's
own agent transcript references the plan's path — the transcript lives under a
per-project directory, so any plan it mentions is unambiguously this project's.

This module extracts those references, parses the referenced plan files, and
appends them (once per content version) to the daily log so the normal
flush→compile pipeline can turn them into `plans/` knowledge articles.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from urllib.parse import unquote

# Matches a plan-path token in any form seen in transcripts:
#   file:///home/user/.cursor/plans/foo_1234.plan.md
#   /home/user/.cursor/plans/foo.plan.md
#   .cursor/plans/lz_server_origin%3Devent_555ce7f2.plan.md
# We capture the whole token, then reduce it to a basename and look it up in
# plans_dir — so this works for any configured plans dir, not a literal path,
# and path-traversal is structurally impossible (only the basename is used).
_PLAN_REF_RE = re.compile(r"[^\s\"'<>\\)]+\.plan\.md")


def extract_plan_refs(transcript_text: str, plans_dir: Path) -> list[Path]:
    """Return the distinct plan files referenced in a transcript, restricted to
    plans_dir and to files that actually exist. Order-preserving.

    Only the basename of each referenced token is used, and it must resolve to
    an existing file inside plans_dir — so a stray or malicious path elsewhere
    in the conversation can never cause us to read an arbitrary file.
    """
    plans_dir = plans_dir.resolve()
    seen: set[str] = set()
    out: list[Path] = []
    for token in _PLAN_REF_RE.findall(transcript_text):
        name = unquote(token).rsplit("/", 1)[-1]  # basename, traversal-safe
        if not name or name in seen:
            continue
        candidate = plans_dir / name
        if not candidate.is_file():
            continue
        seen.add(name)
        out.append(candidate)
    return out


def _strip_scalar(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def parse_plan(path: Path) -> dict:
    """Parse a Cursor plan file's frontmatter (name/overview/isProject/todos)
    and body. Tolerant of the minimal YAML subset Cursor emits — no PyYAML."""
    text = path.read_text(encoding="utf-8")
    name = path.stem.replace(".plan", "")
    overview = ""
    is_project = False
    todos: list[dict] = []
    body = text

    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            front = text[3:end]
            body = text[end + 4:].lstrip("\n")
            in_todos = False
            cur: dict | None = None
            for line in front.splitlines():
                if not line.strip():
                    continue
                indent = len(line) - len(line.lstrip())
                stripped = line.strip()
                if indent == 0:
                    in_todos = False
                    cur = None
                    if stripped.rstrip() == "todos:":
                        in_todos = True
                    elif stripped.startswith("name:"):
                        name = _strip_scalar(stripped[len("name:"):]) or name
                    elif stripped.startswith("overview:"):
                        overview = _strip_scalar(stripped[len("overview:"):])
                    elif stripped.startswith("isProject:"):
                        is_project = _strip_scalar(stripped[len("isProject:"):]).lower() == "true"
                elif in_todos:
                    if stripped.startswith("- "):
                        cur = {"id": "", "content": "", "status": ""}
                        todos.append(cur)
                        stripped = stripped[2:].strip()
                    if cur is not None:
                        for key in ("id", "content", "status"):
                            if stripped.startswith(key + ":"):
                                cur[key] = _strip_scalar(stripped[len(key) + 1:])
                                break

    return {
        "name": name,
        "overview": overview,
        "isProject": is_project,
        "todos": todos,
        "body": body,
    }


MAX_PLAN_BODY_CHARS = 6000


def render_plan_entry(plan: dict, source_name: str) -> str:
    """Render a plan as a daily-log section body."""
    lines: list[str] = []
    lines.append(f"**Source:** `~/.cursor/plans/{source_name}` (Cursor plan mode)")
    if plan.get("overview"):
        lines.append("")
        lines.append(f"**Overview:** {plan['overview']}")
    todos = plan.get("todos") or []
    if todos:
        lines.append("")
        lines.append("**Todos:**")
        for t in todos:
            done = t.get("status", "").lower() == "completed"
            box = "x" if done else " "
            content = t.get("content", "").strip()
            suffix = "" if not t.get("status") else f"  _({t['status']})_"
            lines.append(f"- [{box}] {content}{suffix}")
    body = (plan.get("body") or "").strip()
    if body:
        if len(body) > MAX_PLAN_BODY_CHARS:
            body = body[:MAX_PLAN_BODY_CHARS] + "\n\n_(plan body truncated)_"
        lines.append("")
        lines.append("**Plan Detail:**")
        lines.append("")
        lines.append(body)
    return "\n".join(lines)


def plan_hash(text: str) -> str:
    from hashlib import sha256
    return sha256(text.encode("utf-8")).hexdigest()[:16]


def _load_plans_state(state_file: Path) -> dict:
    if state_file.exists():
        try:
            return json.loads(state_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def _save_plans_state(state_file: Path, state: dict) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")


def capture_session_plans(
    transcript_text: str,
    *,
    plans_dir: Path,
    daily_dir: Path,
    state_file: Path,
    session_id: str,
) -> list[str]:
    """Append any project-attributed plans referenced in this session's
    transcript to the daily log, once per content version. Returns the names
    of plans newly captured (empty if none / all unchanged)."""
    from llm_memory.config import now_iso
    from llm_memory.flush import append_to_daily_log

    refs = extract_plan_refs(transcript_text, plans_dir)
    if not refs:
        return []

    state = _load_plans_state(state_file)
    ingested = state.setdefault("plans", {})
    captured: list[str] = []

    for path in refs:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        h = plan_hash(text)
        prev = ingested.get(path.name)
        if prev and prev.get("hash") == h:
            continue  # already captured this exact version
        try:
            plan = parse_plan(path)
            entry = render_plan_entry(plan, path.name)
            append_to_daily_log(daily_dir, entry, section=f"Plan: {plan['name']}")
        except Exception as e:  # never let plan capture break the hook
            logging.warning("Failed to capture plan %s: %s", path.name, e)
            continue
        ingested[path.name] = {
            "hash": h,
            "captured_at": now_iso(),
            "session_id": session_id,
        }
        captured.append(plan["name"])

    if captured:
        _save_plans_state(state_file, state)
    return captured

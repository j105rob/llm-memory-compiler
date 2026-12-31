"""Compile daily conversation logs into structured knowledge articles."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from llm_memory.config import (
    AGENTS_FILE,
    COMPILE_MAX_TURNS,
    CONCEPTS_DIR,
    CONNECTIONS_DIR,
    DAILY_DIR,
    KNOWLEDGE_DIR,
    PLANS_DIR,
    QA_DIR,
    ROOT_DIR,
    STATE_DIR,
    now_iso,
)
from llm_memory.providers.base import RunIncomplete
from llm_memory.utils import (
    file_hash,
    list_raw_files,
    list_wiki_articles,
    load_state,
    read_wiki_index,
    save_state,
)

# Every prompt ends with these, so the model spends its turns on articles, not on refusals.
FILE_RULES = """
### Working with files:
- Every path in this prompt is absolute. Always use absolute paths; never rely on the working directory.
- Use only Read, Write, Edit, Glob and Grep. There is no shell.
- Edit and Write refuse a file that has not been read in this session: Read an existing file first,
  including knowledge/index.md and knowledge/log.md before changing them.
- Read only the articles this source touches; the index lists every article with a summary.
"""


async def run_compiler(prompt: str, max_turns: int) -> tuple[float, bool]:
    """Run one compile. Returns (cost, finished); an unfinished run is reported, not recorded."""
    from llm_memory.providers import get_provider

    try:
        _, cost = await get_provider().call(
            prompt,
            allowed_tools=["Read", "Write", "Edit", "Glob", "Grep"],
            max_turns=max_turns,
            cwd=str(KNOWLEDGE_DIR.parent),
            use_code_preset=True,
        )
    except RunIncomplete as e:
        print(f"  Incomplete: {e}. Not marked compiled; the next run compiles it again.")
        return e.cost, False
    except Exception as e:
        print(f"  Error: {e}")
        return 0.0, False
    print(f"  Cost: ${cost:.4f}")
    return cost, True


COMPILE_LOCK_FILE = STATE_DIR / "compile.lock"
# A compile run should never legitimately exceed this; older locks are stale.
COMPILE_LOCK_TTL_SECONDS = 30 * 60


def _pid_alive(pid: int) -> bool:
    """Best-effort check whether a process is still running (POSIX + Windows)."""
    if pid <= 0:
        return False
    try:
        if sys.platform == "win32":
            import ctypes

            PROCESS_QUERY_INFORMATION = 0x0400
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
            if not handle:
                return False
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False
    except Exception:
        return True  # If we can't tell, assume alive and don't steal the lock.


def acquire_compile_lock() -> bool:
    """Acquire the single-compile lock. Returns True if acquired, False if another
    compile is already running. Prevents concurrent triggers from racing on
    state.json and redundantly recompiling the same logs."""
    import json as _json
    import time as _time

    STATE_DIR.mkdir(parents=True, exist_ok=True)

    if COMPILE_LOCK_FILE.exists():
        stale = False
        try:
            info = _json.loads(COMPILE_LOCK_FILE.read_text(encoding="utf-8"))
            pid = int(info.get("pid", -1))
            started = float(info.get("started_at", 0))
            age = _time.time() - started
            if age > COMPILE_LOCK_TTL_SECONDS or not _pid_alive(pid):
                stale = True
        except (ValueError, OSError, TypeError):
            stale = True  # Unreadable/corrupt lock — treat as stale.

        if not stale:
            return False
        # Reclaim a stale lock.
        COMPILE_LOCK_FILE.unlink(missing_ok=True)

    COMPILE_LOCK_FILE.write_text(
        _json.dumps({"pid": os.getpid(), "started_at": _time.time()}),
        encoding="utf-8",
    )
    return True


def release_compile_lock() -> None:
    """Release the compile lock if it belongs to this process."""
    import json as _json

    try:
        info = _json.loads(COMPILE_LOCK_FILE.read_text(encoding="utf-8"))
        if int(info.get("pid", -1)) == os.getpid():
            COMPILE_LOCK_FILE.unlink(missing_ok=True)
    except (ValueError, OSError, TypeError):
        pass


async def compile_daily_log(log_path: Path, state: dict) -> float:
    """Compile a single daily log into knowledge articles. Returns API cost."""
    # Ensure the article category directories exist so the compiler can write
    # into any of them (qa/ and plans/ in particular are often absent on
    # older projects).
    for _d in (CONCEPTS_DIR, CONNECTIONS_DIR, QA_DIR, PLANS_DIR):
        _d.mkdir(parents=True, exist_ok=True)

    log_content = log_path.read_text(encoding="utf-8")
    schema = AGENTS_FILE.read_text(encoding="utf-8")
    wiki_index = read_wiki_index()

    timestamp = now_iso()

    prompt = f"""You are a knowledge compiler. Your job is to read a daily conversation log
and extract knowledge into structured wiki articles.

## Schema (AGENTS.md)

{schema}

## Current Wiki Index

{wiki_index}

## Existing Wiki Articles

The index above lists every article under {KNOWLEDGE_DIR}. Read an article before updating it;
leave unrelated articles unread.

## Daily Log to Compile

**File:** {log_path.name}

{log_content}

## Your Task

Read the daily log above and compile it into wiki articles following the schema exactly.

### Rules:

1. **Extract key concepts** - Identify 3-7 distinct concepts worth their own article
2. **Create concept articles** in `knowledge/concepts/` - One .md file per concept
   - Use the exact article format from AGENTS.md (YAML frontmatter + sections)
   - Include `sources:` in frontmatter pointing to the daily log file
   - Use `[[concepts/slug]]` wikilinks to link to related concepts
   - Write in encyclopedia style - neutral, comprehensive
3. **Create connection articles** in `knowledge/connections/` if this log reveals non-obvious
   relationships between 2+ existing concepts
4. **Create Q&A articles** in `knowledge/qa/` for any investigative or ask-mode exchange in
   the log — i.e. a question the user asked about how the system works and the substantive
   answer they received (often captured as `Q:` / `A:` bullets under Key Exchanges).
   - Use the Q&A article format from AGENTS.md (frontmatter with `title: "Q: ..."`, `question:`,
     `consulted:`, `filed:`; body with `## Answer`, `## Sources Consulted`, `## Follow-Up Questions`)
   - Link the answer to the relevant `[[concepts/slug]]` articles via wikilinks
   - Include `sources:` pointing to the daily log file
   - Skip only trivial clarifications that reached no reusable answer
5. **Create Plan articles** in `knowledge/plans/` for any `### Plan: ...` section in the log.
   These are captured Cursor plan-mode plans (name, overview, todos with status, and detail).
   - One `plans/` article per plan, using this format:
     ```markdown
     ---
     title: "Plan: <name>"
     status: <in-progress|completed>   # completed only if all todos are completed
     sources:
       - "daily/{log_path.name}"
     created: {timestamp[:10]}
     updated: {timestamp[:10]}
     ---

     # Plan: <name>

     ## Overview
     <overview>

     ## Todos
     - [x] done item
     - [ ] pending item

     ## Detail
     <the plan detail, condensed to the durable decisions and approach>

     ## Related Concepts
     - [[concepts/relevant-slug]]
     ```
   - Link the plan to the `concepts/` articles it touches via `[[wikilinks]]`.
   - If a `plans/` article for the same plan already exists, UPDATE it (refresh todo
     statuses and detail, add the new daily log to sources) rather than creating a duplicate.
6. **Update existing articles** if this log adds new information to concepts already in the wiki
   - Read the existing article, add the new information, add the source to frontmatter
7. **Update knowledge/index.md** - Add new entries to the table
   - Each entry: `| [[path/slug]] | One-line summary | source-file | {timestamp[:10]} |`
8. **Append to knowledge/log.md** - Add a timestamped entry:
   ```
   ## [{timestamp}] compile | {log_path.name}
   - Source: daily/{log_path.name}
   - Articles created: [[concepts/x]], [[concepts/y]], [[qa/z]], [[plans/p]] (if any)
   - Articles updated: [[concepts/z]] (if any)
   ```

### File paths:
- Write concept articles to: {CONCEPTS_DIR}
- Write connection articles to: {CONNECTIONS_DIR}
- Write Q&A articles to: {QA_DIR}
- Write Plan articles to: {PLANS_DIR}
- Update index at: {KNOWLEDGE_DIR / 'index.md'}
- Append log at: {KNOWLEDGE_DIR / 'log.md'}
{FILE_RULES}
### Quality standards:
- Every article must have complete YAML frontmatter
- Every article must link to at least 2 other articles via [[wikilinks]]
- Key Points section should have 3-5 bullet points
- Details section should have 2+ paragraphs
- Related Concepts section should have 2+ entries
- Sources section should cite the daily log with specific claims extracted
"""

    cost, finished = await run_compiler(prompt, COMPILE_MAX_TURNS)
    if not finished:
        return cost

    state.setdefault("ingested", {})[log_path.name] = {
        "hash": file_hash(log_path),
        "compiled_at": now_iso(),
        "cost_usd": cost,
    }
    state["total_cost"] = state.get("total_cost", 0.0) + cost
    save_state(state)

    return cost


CONSTITUTION_PATH = Path(".specify") / "memory" / "constitution.md"


async def compile_constitution(constitution_file: Path, state: dict) -> float:
    """Compile .specify/memory/constitution.md into a foundational knowledge article."""

    schema = AGENTS_FILE.read_text(encoding="utf-8")
    wiki_index = read_wiki_index()
    constitution_content = constitution_file.read_text(encoding="utf-8")
    timestamp = now_iso()
    source_ref = str(CONSTITUTION_PATH)

    prompt = f"""You are a knowledge compiler. Your job is to read a Speckit project constitution
and distill its governing principles, architectural philosophy, and development guidelines into
a foundational knowledge article that all future articles in this knowledge base will reference.

## Schema (AGENTS.md)

{schema}

## Current Wiki Index

{wiki_index}

## Constitution to Compile

**Source:** {source_ref}

{constitution_content}

## Your Task

Extract the core principles and decisions from this constitution into one or more knowledge articles.

### Rules:

1. **Create a primary constitution article** at `knowledge/concepts/project-constitution.md`
   - Summarise the project's governing principles, architecture philosophy, and non-negotiable constraints
   - This article will be referenced by all future spec and daily-log compilations
2. **Create additional concept articles** if the constitution defines distinct concepts worth
   their own article (e.g. a specific security model, a core data flow pattern)
3. **Update knowledge/index.md** with new entries:
   - Each entry: `| [[path/slug]] | One-line summary | {source_ref} | {timestamp[:10]} |`
4. **Append to knowledge/log.md**:
   ```
   ## [{timestamp}] compile | {source_ref}
   - Source: {source_ref}
   - Articles created: [[concepts/project-constitution]], ...
   ```

### File paths:
- Write concept articles to: {CONCEPTS_DIR}
- Write connection articles to: {CONNECTIONS_DIR}
- Update index at: {KNOWLEDGE_DIR / 'index.md'}
- Append log at: {KNOWLEDGE_DIR / 'log.md'}
{FILE_RULES}
### Quality standards:
- Complete YAML frontmatter on every article
- At least 3 bullet points in Key Points
- At least 2 paragraphs in Details
- Sources section must cite {source_ref}
"""

    cost, finished = await run_compiler(prompt, COMPILE_MAX_TURNS)
    if not finished:
        return cost

    state["constitution"] = {
        "hash": file_hash(constitution_file),
        "compiled_at": now_iso(),
        "cost_usd": cost,
    }
    state["total_cost"] = state.get("total_cost", 0.0) + cost
    save_state(state)

    return cost


def _spec_hash(feature_dir: Path) -> str:
    """Return a combined hash of all readable files in a spec feature directory."""
    import hashlib as _hl
    h = _hl.sha256()
    for path in sorted(feature_dir.rglob("*")):
        if path.is_file():
            h.update(path.name.encode())
            h.update(path.read_bytes())
    return h.hexdigest()[:16]


async def compile_spec(feature_dir: Path, state: dict) -> float:
    """Compile a Speckit feature directory into knowledge articles. Returns API cost."""

    schema = AGENTS_FILE.read_text(encoding="utf-8")
    wiki_index = read_wiki_index()

    # Gather spec artifacts
    spec_parts: list[str] = []
    for fname in ("spec.md", "plan.md", "tasks.md", "research.md"):
        p = feature_dir / fname
        if p.exists():
            spec_parts.append(f"### {fname}\n\n{p.read_text(encoding='utf-8')}")
    contracts_dir = feature_dir / "contracts"
    if contracts_dir.exists():
        for cp in sorted(contracts_dir.rglob("*.md")):
            spec_parts.append(
                f"### contracts/{cp.relative_to(contracts_dir)}\n\n{cp.read_text(encoding='utf-8')}"
            )
    spec_content = "\n\n---\n\n".join(spec_parts)

    timestamp = now_iso()
    source_ref = f"specs/{feature_dir.name}"

    prompt = f"""You are a knowledge compiler. Your job is to read a Speckit feature specification
and extract the key technical decisions, architecture choices, and design patterns into
structured wiki knowledge articles.

## Schema (AGENTS.md)

{schema}

## Current Wiki Index

{wiki_index}

## Spec Artifacts to Compile

**Feature:** {feature_dir.name}

{spec_content}

## Your Task

Read the specification artifacts above and compile them into wiki articles following the schema exactly.
Focus on decisions, constraints, patterns, and architecture choices — not on task checklists or
implementation steps that belong only in the spec.

### Rules:

1. **Extract key decisions** - Identify 2-5 distinct concepts worth their own article
2. **Create concept articles** in `knowledge/concepts/` - One .md file per concept
   - Use the exact article format from AGENTS.md (YAML frontmatter + sections)
   - Include `sources:` in frontmatter pointing to `{source_ref}`
   - Use `[[concepts/slug]]` wikilinks to link to related concepts
   - Write in encyclopedia style - neutral, comprehensive
3. **Create connection articles** in `knowledge/connections/` if the spec reveals non-obvious
   relationships between 2+ components or systems
4. **Update existing articles** if this spec adds new information to concepts already in the wiki
   - Use the Read tool to read `{KNOWLEDGE_DIR}/<article-path>` before updating it
   - Add the new information and add `{source_ref}` to the sources frontmatter
5. **Update knowledge/index.md** - Add new entries to the table
   - Each entry: `| [[path/slug]] | One-line summary | {source_ref} | {timestamp[:10]} |`
6. **Append to knowledge/log.md** - Add a timestamped entry:
   ```
   ## [{timestamp}] compile | {source_ref}
   - Source: {source_ref}
   - Articles created: [[concepts/x]], [[concepts/y]]
   - Articles updated: [[concepts/z]] (if any)
   ```

### Finding existing articles:
The Wiki Index above lists all existing articles with summaries. Use the Read tool to read any
article at `{KNOWLEDGE_DIR}/<path>` before deciding to create a new one or update an existing one.

### File paths:
- Write concept articles to: {CONCEPTS_DIR}
- Write connection articles to: {CONNECTIONS_DIR}
- Update index at: {KNOWLEDGE_DIR / 'index.md'}
- Append log at: {KNOWLEDGE_DIR / 'log.md'}
{FILE_RULES}
### Quality standards:
- Every article must have complete YAML frontmatter
- Every article must link to at least 2 other articles via [[wikilinks]]
- Key Points section should have 3-5 bullet points
- Details section should have 2+ paragraphs
- Related Concepts section should have 2+ entries
- Sources section should cite the spec with the specific decision or pattern extracted
"""

    cost, finished = await run_compiler(prompt, COMPILE_MAX_TURNS)
    if not finished:
        return cost

    state.setdefault("specs", {})[feature_dir.name] = {
        "hash": _spec_hash(feature_dir),
        "compiled_at": now_iso(),
        "cost_usd": cost,
    }
    state["total_cost"] = state.get("total_cost", 0.0) + cost
    save_state(state)

    return cost


def main() -> None:
    # compile.log is a file: without line buffering stdout lands after stderr, out of order.
    sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser(description="Compile daily logs into knowledge articles")
    parser.add_argument("--all", action="store_true", help="Force recompile all logs and specs")
    parser.add_argument("--file", type=str, help="Compile a specific daily log file")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be compiled")
    parser.add_argument("--logs-only", action="store_true", help="Compile daily logs only, skip specs")
    parser.add_argument("--specs-only", action="store_true", help="Compile specs only, skip daily logs")
    args = parser.parse_args()

    state = load_state()

    # ── Daily logs ──
    to_compile: list[Path] = []
    if not args.specs_only:
        if args.file:
            target = Path(args.file)
            if not target.is_absolute():
                target = DAILY_DIR / target.name
            if not target.exists():
                target = ROOT_DIR / args.file
            if not target.exists():
                print(f"Error: {args.file} not found")
                sys.exit(1)
            to_compile = [target]
        else:
            all_logs = list_raw_files()
            if args.all:
                to_compile = all_logs
            else:
                for log_path in all_logs:
                    prev = state.get("ingested", {}).get(log_path.name, {})
                    if not prev or prev.get("hash") != file_hash(log_path):
                        to_compile.append(log_path)

    # ── Constitution ──
    constitution_file: Path | None = None
    if not args.logs_only and not args.file:
        candidate = ROOT_DIR / CONSTITUTION_PATH
        if candidate.exists():
            prev = state.get("constitution", {})
            if args.all or not prev or prev.get("hash") != file_hash(candidate):
                constitution_file = candidate

    # ── Spec features ──
    specs_to_compile: list[Path] = []
    if not args.logs_only and not args.file:
        specs_dir = ROOT_DIR / "specs"
        if specs_dir.exists():
            for feature_dir in sorted(specs_dir.iterdir()):
                if not feature_dir.is_dir() or not (feature_dir / "spec.md").exists():
                    continue
                if args.all:
                    specs_to_compile.append(feature_dir)
                else:
                    prev = state.get("specs", {}).get(feature_dir.name, {})
                    if not prev or prev.get("hash") != _spec_hash(feature_dir):
                        specs_to_compile.append(feature_dir)

    if not to_compile and not constitution_file and not specs_to_compile:
        print("Nothing to compile - all daily logs, constitution, and specs are up to date.")
        return

    prefix = "[DRY RUN] " if args.dry_run else ""
    if constitution_file:
        print(f"{prefix}Constitution to compile:")
        print(f"  - {CONSTITUTION_PATH}")
    if to_compile:
        print(f"{prefix}Daily logs to compile ({len(to_compile)}):")
        for f in to_compile:
            print(f"  - {f.name}")
    if specs_to_compile:
        print(f"{prefix}Specs to compile ({len(specs_to_compile)}):")
        for d in specs_to_compile:
            print(f"  - specs/{d.name}")

    if args.dry_run:
        return

    # Serialize compile runs: concurrent triggers would race on state.json and
    # redundantly recompile the same logs (see compile.log churn).
    if not acquire_compile_lock():
        print("Another compile is already running — skipping this run.")
        return

    total_cost = 0.0
    print(f"\n=== lmc compile started {now_iso()} ===")

    try:
        if constitution_file:
            print(f"\nCompiling constitution...")
            cost = asyncio.run(compile_constitution(constitution_file, state))
            total_cost += cost
            print("  Done.")

        for i, log_path in enumerate(to_compile, 1):
            print(f"\n[{i}/{len(to_compile)}] Compiling {log_path.name}...")
            cost = asyncio.run(compile_daily_log(log_path, state))
            total_cost += cost
            print("  Done.")

        for i, feature_dir in enumerate(specs_to_compile, 1):
            print(f"\n[{i}/{len(specs_to_compile)}] Compiling specs/{feature_dir.name}...")
            cost = asyncio.run(compile_spec(feature_dir, state))
            total_cost += cost
            print("  Done.")
    finally:
        release_compile_lock()

    articles = list_wiki_articles()
    print(f"\nCompilation complete at {now_iso()}. Total cost: ${total_cost:.2f}")
    print(f"Knowledge base: {len(articles)} articles")


if __name__ == "__main__":
    main()

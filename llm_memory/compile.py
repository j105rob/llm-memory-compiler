"""Compile daily conversation logs into structured knowledge articles."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from llm_memory.config import (
    AGENTS_FILE,
    CONCEPTS_DIR,
    CONNECTIONS_DIR,
    DAILY_DIR,
    KNOWLEDGE_DIR,
    ROOT_DIR,
    now_iso,
)
from llm_memory.utils import (
    file_hash,
    list_raw_files,
    list_wiki_articles,
    load_state,
    read_wiki_index,
    save_state,
)


async def compile_daily_log(log_path: Path, state: dict) -> float:
    """Compile a single daily log into knowledge articles. Returns API cost."""
    from llm_memory.providers import get_provider

    log_content = log_path.read_text(encoding="utf-8")
    schema = AGENTS_FILE.read_text(encoding="utf-8")
    wiki_index = read_wiki_index()

    existing_articles_context = ""
    existing = {}
    for article_path in list_wiki_articles():
        rel = article_path.relative_to(KNOWLEDGE_DIR)
        existing[str(rel)] = article_path.read_text(encoding="utf-8")

    if existing:
        parts = []
        for rel_path, content in existing.items():
            parts.append(f"### {rel_path}\n```markdown\n{content}\n```")
        existing_articles_context = "\n\n".join(parts)

    timestamp = now_iso()

    prompt = f"""You are a knowledge compiler. Your job is to read a daily conversation log
and extract knowledge into structured wiki articles.

## Schema (AGENTS.md)

{schema}

## Current Wiki Index

{wiki_index}

## Existing Wiki Articles

{existing_articles_context if existing_articles_context else "(No existing articles yet)"}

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
4. **Update existing articles** if this log adds new information to concepts already in the wiki
   - Read the existing article, add the new information, add the source to frontmatter
5. **Update knowledge/index.md** - Add new entries to the table
   - Each entry: `| [[path/slug]] | One-line summary | source-file | {timestamp[:10]} |`
6. **Append to knowledge/log.md** - Add a timestamped entry:
   ```
   ## [{timestamp}] compile | {log_path.name}
   - Source: daily/{log_path.name}
   - Articles created: [[concepts/x]], [[concepts/y]]
   - Articles updated: [[concepts/z]] (if any)
   ```

### File paths:
- Write concept articles to: {CONCEPTS_DIR}
- Write connection articles to: {CONNECTIONS_DIR}
- Update index at: {KNOWLEDGE_DIR / 'index.md'}
- Append log at: {KNOWLEDGE_DIR / 'log.md'}

### Quality standards:
- Every article must have complete YAML frontmatter
- Every article must link to at least 2 other articles via [[wikilinks]]
- Key Points section should have 3-5 bullet points
- Details section should have 2+ paragraphs
- Related Concepts section should have 2+ entries
- Sources section should cite the daily log with specific claims extracted
"""

    cost = 0.0
    provider = get_provider()

    try:
        _, cost = await provider.call(
            prompt,
            allowed_tools=["Read", "Write", "Edit", "Glob", "Grep"],
            max_turns=30,
            cwd=str(ROOT_DIR),
            use_code_preset=True,
        )
        print(f"  Cost: ${cost:.4f}")
    except Exception as e:
        print(f"  Error: {e}")
        return 0.0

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
    from llm_memory.providers import get_provider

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

### Quality standards:
- Complete YAML frontmatter on every article
- At least 3 bullet points in Key Points
- At least 2 paragraphs in Details
- Sources section must cite {source_ref}
"""

    cost = 0.0
    provider = get_provider()

    try:
        _, cost = await provider.call(
            prompt,
            allowed_tools=["Read", "Write", "Edit", "Glob", "Grep"],
            max_turns=20,
            cwd=str(ROOT_DIR),
            use_code_preset=True,
        )
        print(f"  Cost: ${cost:.4f}")
    except Exception as e:
        print(f"  Error: {e}")
        return 0.0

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
    from llm_memory.providers import get_provider

    schema = AGENTS_FILE.read_text(encoding="utf-8")
    wiki_index = read_wiki_index()

    existing_articles_context = ""
    existing = {}
    for article_path in list_wiki_articles():
        rel = article_path.relative_to(KNOWLEDGE_DIR)
        existing[str(rel)] = article_path.read_text(encoding="utf-8")

    if existing:
        parts = []
        for rel_path, content in existing.items():
            parts.append(f"### {rel_path}\n```markdown\n{content}\n```")
        existing_articles_context = "\n\n".join(parts)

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

## Existing Wiki Articles

{existing_articles_context if existing_articles_context else "(No existing articles yet)"}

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
   - Read the existing article, add the new information, add the source to frontmatter
5. **Update knowledge/index.md** - Add new entries to the table
   - Each entry: `| [[path/slug]] | One-line summary | {source_ref} | {timestamp[:10]} |`
6. **Append to knowledge/log.md** - Add a timestamped entry:
   ```
   ## [{timestamp}] compile | {source_ref}
   - Source: {source_ref}
   - Articles created: [[concepts/x]], [[concepts/y]]
   - Articles updated: [[concepts/z]] (if any)
   ```

### File paths:
- Write concept articles to: {CONCEPTS_DIR}
- Write connection articles to: {CONNECTIONS_DIR}
- Update index at: {KNOWLEDGE_DIR / 'index.md'}
- Append log at: {KNOWLEDGE_DIR / 'log.md'}

### Quality standards:
- Every article must have complete YAML frontmatter
- Every article must link to at least 2 other articles via [[wikilinks]]
- Key Points section should have 3-5 bullet points
- Details section should have 2+ paragraphs
- Related Concepts section should have 2+ entries
- Sources section should cite the spec with the specific decision or pattern extracted
"""

    cost = 0.0
    provider = get_provider()

    try:
        _, cost = await provider.call(
            prompt,
            allowed_tools=["Read", "Write", "Edit", "Glob", "Grep"],
            max_turns=30,
            cwd=str(ROOT_DIR),
            use_code_preset=True,
        )
        print(f"  Cost: ${cost:.4f}")
    except Exception as e:
        print(f"  Error: {e}")
        return 0.0

    state.setdefault("specs", {})[feature_dir.name] = {
        "hash": _spec_hash(feature_dir),
        "compiled_at": now_iso(),
        "cost_usd": cost,
    }
    state["total_cost"] = state.get("total_cost", 0.0) + cost
    save_state(state)

    return cost


def main() -> None:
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

    total_cost = 0.0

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

    articles = list_wiki_articles()
    print(f"\nCompilation complete. Total cost: ${total_cost:.2f}")
    print(f"Knowledge base: {len(articles)} articles")


if __name__ == "__main__":
    main()

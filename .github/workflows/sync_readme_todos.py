#!/usr/bin/env python3
import difflib
import re
import subprocess
from pathlib import Path

HEADING = "### 📝 Complete TODO List"
ENTRY_RE = re.compile(
    r"^- \[ \] \*\*(?P<path>[^*]+):(?P<line>\d+)\*\* - (?P<desc>.*?)\s*$"
)


def run_git(*args, check=True):
    return subprocess.check_output(["git", *args], text=True, stderr=subprocess.STDOUT)


def parse_todos(text):
    items = []
    for lineno, line in enumerate(text.splitlines(), 1):
        match = re.search(r"\bTODO\b", line)
        if match is None:
            continue
        hash_pos = line.rfind("#", 0, match.start())
        if hash_pos == -1:
            continue
        desc = line[match.end():]
        # Remove the separator after TODO only when it is a direct colon.
        # Parenthetical authors such as TODO(author) are preserved.
        desc = re.sub(r"^\s*:?\s*", "", desc).strip()
        if desc:
            items.append({"line": lineno, "desc": desc})
    return items


def parse_readme(readme):
    lines = readme.splitlines(keepends=True)
    heading_idx = None
    for idx, line in enumerate(lines):
        if line.strip() == HEADING:
            heading_idx = idx
            break
    if heading_idx is None:
        raise RuntimeError("TODO heading was not found")

    first_entry = None
    last_entry = None
    for idx in range(heading_idx + 1, len(lines)):
        stripped = lines[idx].strip()
        if stripped.startswith("## "):
            break
        if lines[idx].startswith("- [ ]"):
            if first_entry is None:
                first_entry = idx
            last_entry = idx

    if first_entry is None or last_entry is None:
        raise RuntimeError("No TODO entries were found")

    entries = []
    for idx in range(first_entry, last_entry + 1):
        match = ENTRY_RE.match(lines[idx].rstrip("\r\n"))
        if match is None:
            continue
        entries.append({
            "path": match.group("path"),
            "line": int(match.group("line")),
            "desc": match.group("desc"),
            "source_line": idx,
        })
    return lines, first_entry, last_entry, entries


def map_todo_items(old_items, new_items):
    old_desc = [item["desc"] for item in old_items]
    new_desc = [item["desc"] for item in new_items]
    matcher = difflib.SequenceMatcher(a=old_desc, b=new_desc, autojunk=False)
    mapping = {}
    for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(old_end - old_start):
                mapping[old_start + offset] = new_start + offset
        elif tag == "replace":
            # Pair identical text inside replacement blocks. The project's
            # main-to-dev changes delete markers rather than rewriting them.
            for old_idx in range(old_start, old_end):
                for new_idx in range(new_start, new_end):
                    if old_desc[old_idx] == new_desc[new_idx]:
                        mapping[old_idx] = new_idx
                        break
    return mapping


def format_entry(entry):
    return f"- [ ] **{entry['path']}:{entry['line']}** - {entry['desc']}\n"


def main():
    readme_path = Path("README.md")
    readme = readme_path.read_text()
    lines, first_idx, last_idx, entries = parse_readme(readme)
    by_path = {}
    for entry in entries:
        by_path.setdefault(entry["path"], []).append(entry)

    changed_files = [
        path for path in run_git(
            "diff", "--name-only", "--diff-filter=AM",
            "origin/main", "HEAD", "--", "*.py"
        ).splitlines() if path and not path.startswith(".github/")
    ]
    print("Changed Python files:", changed_files)

    removed_count = 0
    updated_count = 0
    added_count = 0
    warnings = []

    for path in changed_files:
        try:
            old_text = run_git("show", f"origin/main:{path}")
        except subprocess.CalledProcessError:
            old_text = ""
        new_text = Path(path).read_text()
        old_items = parse_todos(old_text)
        new_items = parse_todos(new_text)
        old_line_to_idx = {item["line"]: idx for idx, item in enumerate(old_items)}
        mapping = map_todo_items(old_items, new_items)

        path_entries = by_path.get(path, [])
        mapped_old_indexes = set()
        updated_entries = []

        for entry in path_entries:
            old_line = entry["line"]
            old_idx = old_line_to_idx.get(old_line)
            if old_idx is None:
                candidates = [
                    idx for idx, item in enumerate(old_items)
                    if item["desc"] == entry["desc"]
                ]
                if candidates:
                    old_idx = candidates[0]

            if old_idx is None:
                warning = f"README entry not found in main TODO scan: {path}:{old_line} {entry['desc']}"
                warnings.append(warning)
                print("WARN:", warning)
                updated_entries.append(entry)
                continue

            mapped_old_indexes.add(old_idx)
            new_idx = mapping.get(old_idx)
            if new_idx is None:
                removed_count += 1
                print(f"REMOVE {path}:{old_line} - {entry['desc']}")
                continue

            new_item = new_items[new_idx]
            if entry["line"] != new_item["line"]:
                updated_count += 1
                print(f"UPDATE {path}:{old_line} -> {new_item['line']} - {new_item['desc']}")
            else:
                print(f"KEEP {path}:{new_item['line']} - {new_item['desc']}")

            updated_entries.append({
                "path": path,
                "line": new_item["line"],
                "desc": entry["desc"],
            })

        used_new_indexes = set()
        for old_idx in mapped_old_indexes:
            new_idx = mapping.get(old_idx)
            if new_idx is not None:
                used_new_indexes.add(new_idx)

        for new_idx, item in enumerate(new_items):
            if new_idx in used_new_indexes:
                continue
            added_count += 1
            print(f"ADD {path}:{item['line']} - {item['desc']}")
            updated_entries.append({
                "path": path,
                "line": item["line"],
                "desc": item["desc"],
            })

        by_path[path] = updated_entries

    all_entries = []
    for path in sorted(by_path):
        all_entries.extend(by_path[path])
    all_entries.sort(key=lambda e: (e["path"], e["line"]))

    keys = [(e["path"], e["line"]) for e in all_entries]
    if keys != sorted(keys):
        raise RuntimeError("TODO entries are not sorted by path and line")
    if not any(line.strip() == HEADING for line in lines):
        raise RuntimeError("TODO heading disappeared")

    new_readme = "".join(
        lines[:first_idx]
        + [format_entry(entry) for entry in all_entries]
        + lines[last_idx + 1:]
    )
    if not new_readme.endswith("\n"):
        new_readme += "\n"
    readme_path.write_text(new_readme)

    print(
        f"Summary: {len(all_entries)} total entries; "
        f"{removed_count} removed, {updated_count} lines updated, "
        f"{added_count} added; {len(warnings)} warnings"
    )
    if warnings:
        raise RuntimeError("Unmatched README entries; inspect log before committing")


if __name__ == "__main__":
    main()

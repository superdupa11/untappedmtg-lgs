"""Compares two snapshot_endpoints.py runs. Exits 0 when they match, 1 when anything differs.

usage: .venv/bin/python tests/parity/diff_snapshots.py BASELINE_DIR CANDIDATE_DIR [--max-lines 60] [--ignore-order]

--ignore-order treats bodies that differ only in row order as matching, for comparing database
engines whose collations sort some names differently (docs/postgres_migration.md). JSON bodies
compare with every list sorted. HTML bodies compare as sorted lines, with each inline
`const|let|var name = <JSON>;` data line canonicalized the same way.
"""
import argparse
import difflib
import json
import re
import sys
from pathlib import Path

JS_DATA_LINE = re.compile(r"^(const|let|var) (\w+) = (.*);$")


def load(directory: Path) -> dict:
    return json.loads((directory / "manifest.json").read_text(encoding="utf-8"))


def canonical(value):
    """Sorts every list, recursively, so values that differ only in element order compare equal."""
    if isinstance(value, dict):
        return {k: canonical(v) for k, v in value.items()}
    if isinstance(value, list):
        return sorted((canonical(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))
    return value


def order_insensitive(text: str, content_type: str) -> list[str]:
    if "json" in content_type:
        try:
            return json.dumps(canonical(json.loads(text)), sort_keys=True, indent=1, ensure_ascii=False).splitlines()
        except ValueError:
            return text.splitlines()
    lines = []
    for line in text.splitlines():
        match = JS_DATA_LINE.match(line)
        if match:
            try:
                data = json.dumps(canonical(json.loads(match[3])), sort_keys=True, ensure_ascii=False)
                line = f"{match[1]} {match[2]} = {data};"
            except ValueError:
                pass
        lines.append(line)
    return sorted(lines)


def main():
    ap = argparse.ArgumentParser(description="Diff two endpoint snapshots.")
    ap.add_argument("baseline", type=Path)
    ap.add_argument("candidate", type=Path)
    ap.add_argument("--max-lines", type=int, default=60, help="diff lines shown per endpoint")
    ap.add_argument("--ignore-order", action="store_true", help="treat order-only differences as matching")
    args = ap.parse_args()

    base, cand = load(args.baseline), load(args.candidate)
    problems = 0
    for path in sorted(base.keys() - cand.keys()):
        print(f"MISSING  {path}  (only in baseline)")
        problems += 1
    for path in sorted(cand.keys() - base.keys()):
        print(f"EXTRA    {path}  (only in candidate)")
        problems += 1

    same = order_only = 0
    for path in sorted(base.keys() & cand.keys(), key=lambda p: base[p]["file"]):
        b, c = base[path], cand[path]
        if b["status"] == c["status"] and b["sha256"] == c["sha256"]:
            same += 1
            continue
        before = (args.baseline / b["file"]).read_text(encoding="utf-8").splitlines()
        after = (args.candidate / c["file"]).read_text(encoding="utf-8").splitlines()
        if args.ignore_order:
            before = order_insensitive("\n".join(before), b["contentType"])
            after = order_insensitive("\n".join(after), c["contentType"])
            if b["status"] == c["status"] and before == after:
                order_only += 1
                print(f"ORDER    {path}")
                continue
        problems += 1
        print(f"\nDIFF     {path}  (status {b['status']} -> {c['status']})")
        lines = list(difflib.unified_diff(before, after, "baseline", "candidate", n=1, lineterm=""))
        for line in lines[:args.max_lines]:
            print(f"    {line}")
        if len(lines) > args.max_lines:
            print(f"    ... {len(lines) - args.max_lines} more line(s)")

    order_note = f", {order_only} order-only" if args.ignore_order else ""
    print(f"\n{same} identical{order_note}, {problems} difference(s)")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()

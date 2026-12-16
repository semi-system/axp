#!/usr/bin/env python3
"""Reject commit messages that carry AI names or attribution lines.

Implements RULE.md §3: no AI names or attribution anywhere in commit
messages. Scans every commit reachable from HEAD by default, or the
commits in --range (e.g. "origin/main..HEAD").

Exit status: 0 when clean, 1 when a forbidden pattern is found,
2 when git fails.
"""

import argparse
import re
import subprocess
import sys

FORBIDDEN = [
    (re.compile(r"(?im)^\s*co-authored-by:.*\b(claude|anthropic|openai|chatgpt|gpt-?\d|copilot|gemini|bard|llm)\b"),
     "Co-Authored-By line naming an AI"),
    (re.compile(r"(?im)^\s*co-authored-by:.*noreply@anthropic\.com"),
     "Co-Authored-By line with an AI vendor address"),
    (re.compile(r"(?i)generated (with|by) .{0,40}\b(claude|chatgpt|gpt|copilot|gemini|ai)\b"),
     "'Generated with/by <AI>' attribution"),
    (re.compile(r"(?i)\b(claude|anthropic|chatgpt|copilot)\b"),
     "AI product or vendor name"),
    (re.compile("\U0001F916"),
     "robot emoji attribution"),
]

RECORD_SEP = "\x1e"
FIELD_SEP = "\x00"


def read_commits(rev_range):
    cmd = ["git", "log", "--format=%H" + "%x00" + "%B" + "%x1e"]
    if rev_range:
        cmd.append(rev_range)
    try:
        out = subprocess.run(cmd, check=True, capture_output=True, text=True, encoding="utf-8").stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        detail = getattr(exc, "stderr", "") or str(exc)
        print("check_commits: git log failed: " + detail.strip(), file=sys.stderr)
        sys.exit(2)
    commits = []
    for record in out.split(RECORD_SEP):
        record = record.strip("\n")
        if not record:
            continue
        sha, _, body = record.partition(FIELD_SEP)
        commits.append((sha.strip(), body))
    return commits


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--range", dest="rev_range", default="",
                        help="git revision range to check (default: all of HEAD)")
    args = parser.parse_args()

    commits = read_commits(args.rev_range)
    failures = 0
    for sha, body in commits:
        for pattern, reason in FORBIDDEN:
            match = pattern.search(body)
            if match:
                failures += 1
                print("commit {}: {} -> {!r}".format(sha[:12], reason, match.group(0).strip()))
                break
    print("check_commits: {} commit(s) checked, {} violation(s)".format(len(commits), failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

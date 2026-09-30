---
name: write-adr
description: Record an architecture decision (ADR) for Platybus. Use when choosing or changing a core dependency, storage/table format, module boundary, public config format or deployment approach.
---

# Write an ADR

1. Find the next number: highest `docs/adr/NNNN-*.md` + 1, zero-padded to 4 digits.
2. Copy `docs/adr/0000-template.md` to `docs/adr/NNNN-<kebab-title>.md`.
3. Fill every section briefly and concretely: context with constraints, the decision in
   one or two sentences, at least two real alternatives with the reason for rejecting
   each, and consequences split into + and −.
4. Status `proposed` unless the user has already agreed; date = today (YYYY-MM-DD).
5. If it supersedes an ADR, set the old one's status to `superseded by NNNN`.
6. Update docs/ARCHITECTURE.md and docs/PLAN.md if the decision changes them.

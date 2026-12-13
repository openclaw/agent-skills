# AGENTS.md

Public shared skills for agent workflows.

## Rules

- Canonical shared skills live under `skills/<name>/SKILL.md`.
- Keep repo-specific workflows out unless they are useful as public examples.
- Keep secrets, private hostnames, private account IDs, and private URLs out.
- Skill descriptions: short trigger phrase, not full documentation.
- Skill bodies: operational, terse, current.
- Helper scripts belong under `skills/<name>/scripts/`.
- Validate after edits: `scripts/validate-skills`.
- Do not edit generated/vendor copies in downstream repos; update here, then sync.
- Autoreview consumers use one shared installation and a Markdown entrypoint. Do not restore vendored autoreview implementations or tests.

## Source comments

Keep explanatory comments and prose documentation blocks out of source code.
Put operating procedures in `SKILL.md` or a linked reference. Express
invariants in code and tests.

Preserve legal and third-party notices, tool directives, type tags and wording
required by a verified external contract. Keep generated and vendored code,
runtime strings, docstrings and fixtures intact. The catalog validator reads
`name` and `description` from each skill's frontmatter.

## Layout

- `skills/autoreview`: shared closeout/code-review helper.
- `skills/beam`: redacted read-only coding-session publication.
- `skills/crabbox`: shared Crabbox/Testbox remote validation workflow.
- `skills/team-handoff`: one-request worktree session handoff to a shared Gateway.

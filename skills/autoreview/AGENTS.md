# Autoreview Skill

- Canonical source: `openclaw/agent-skills`, under `skills/autoreview`.
- Make and validate shared changes here, then update the shared installation.
- Downstream repositories keep only the Markdown entrypoint from `references/repository-entrypoint.md`. Do not vendor this implementation, its tests, or its full instructions.
- Keep repository-specific review requirements in that repository's instructions. Shared behavior and fixes belong upstream here.
- Follow the [source comment policy](https://github.com/openclaw/agent-skills/blob/main/AGENTS.md#source-comments) in executable helpers. Keep the examples read by the review tests intact.

---
name: autoreview
description: Use when the user explicitly asks for autoreview or second-model structured AI code review of a git-backed diff, local changes, branch, PR, or commit. Triggered by autoreview, Codex, Claude, Droid, Copilot, panel review, and explicit final second-model review closeout.
---

# Auto Review

## Contract

- Use canonical [autoreview skill](https://github.com/openclaw/agent-skills/tree/main/skills/autoreview).
- Before reviewing: read complete installed `~/.agents/skills/autoreview/SKILL.md`
  + required references. Another operator-selected location: use that installation.
- Repository entrypoint contains no review implementation.

- Skill missing: reuse or clone `https://github.com/openclaw/agent-skills`;
  run `python3 scripts/install-skills autoreview` from checkout.
- Windows: use `python`. Symlinks unavailable: `--mode copy` available.

- Run shared `scripts/autoreview` helper as an executable from reviewed repository;
  preserve working directory. Follow repository review requirements + canonical skill.
- Codex CLI unavailable: follow the canonical skill's Copilot subagent route,
  preferring an accessible Codex model or a comparable model. Preserve repository
  scope and severity requirements; disclose host/model and limitations. This is
  not a helper engine and does not provide helper isolation or validated status.

- Keep shared fixes/instructions upstream in `openclaw/agent-skills`.
- Update shared checkout once for all symlinked consumers; reinstall copy-mode
  skills after source update. Never add repository-local helpers or test copies.

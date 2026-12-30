# OpenClaw Agent Skills

![Agent Skills banner](docs/assets/readme-banner.jpg)

Shared skills for coding agents that work on OpenClaw projects.

This repo is the public canonical source for common workflows such as review
closeout and remote validation. The goal is simple: write a workflow once,
reuse it everywhere, and avoid hand-copying long `SKILL.md` files across every
repo. See [VISION.md](VISION.md) for catalog boundaries and admission principles.

## Included Skills

- `agent-transcript`: local-only, redacted PR/issue transcript provenance.
- `autoreview`: structured closeout/code-review workflow plus helper script.
- `behavior-validator`: source-blind validation of user-visible behavior against
  a contract.
- [`beam`](skills/beam/README.md): self-contained, authenticated, redacted
  publication of local coding sessions to a read-only OpenClaw catalog.
- `crabbox`: Crabbox/Testbox remote validation workflow for broad or CI-parity
  proof.
- `handoff`: path-free prompt handoff workflow for delegating a task to another
  agent.
- [`proof-video`](skills/proof-video/SKILL.md): measured screenshot annotations and
  captioned PR videos, with OpenClaw capture and rendering examples.
- `readme-standard`: house README structure, badge row, tone, and verification
  gates for steipete/openclaw repos.
- `session-viewer`: local searchable HTML viewer for agent session JSONL.
- `team-handoff`: start a seeded worktree session on a shared OpenClaw Gateway as
  yourself in one request.

Repo-specific product skills should stay in the repo they describe. For example,
an `acpx` usage skill belongs in `openclaw/acpx`; a general review helper belongs
here.

## Where skills live

Keep one active installation of each skill name per agent profile. If you use a
tool's own `autoreview`, `beam`, or `crabbox` skill, install only the other skills
you want from this catalog. The full-catalog marketplace plugin includes all
three. Follow the [switching and rollback steps](docs/RELEASING.md#switching-to-a-tool-owned-skill)
before replacing an existing installation.

### Auto Review

- Use the released Python skill for repository reviews and for Gateways that
  load the skill from a skill library.
  [Shared install](#shared-autoreview) ·
  [Pinned source archives](docs/RELEASING.md#installing-a-pinned-source).
- For native development, build Auto Review from its own repository and export
  and verify its matching skill. If you also use the released Python skill,
  check that the profile for native development discovers only the native copy.
  [Native setup](https://github.com/openclaw/autoreview#install-the-matching-development-skill).
- For sandboxed reviews through an OpenClaw Gateway, follow the plugin's setup for
  the Python skill or a native guest build.
  [Gateway setup](https://docs.openclaw.ai/tools/autoreview).

### Beam

- Install the released Beam CLI from its own repository. Run `beam doctor --json`
  to see which harnesses it can use, then use its skill for the native CLI workflow.
  [Beam CLI](https://github.com/openclaw/beam#install) ·
  [Beam CLI skill](https://github.com/openclaw/beam/blob/main/integrations/skill/SKILL.md).
- Keep the [catalog sender](skills/beam/README.md) if your OpenClaw Gateway workflow
  uses the bundled Node.js sender or its existing lifecycle hooks.

### Crabbox

- Install the Crabbox CLI from its own repository and use its generic skill for
  CLI operations. To select it through the `skills` CLI, run
  `npx skills add https://github.com/openclaw/crabbox --skill crabbox`.
  [Crabbox CLI](https://github.com/openclaw/crabbox#install) ·
  [Crabbox skill installation](https://github.com/openclaw/crabbox/blob/main/docs/integrations/agents.md#install-through-ecosystem-skill-managers).
- Use the [catalog workflow](skills/crabbox/SKILL.md) when your OpenClaw validation
  instructions rely on its CI fallback, source-trust rules, or lease procedures.

### OpenClaw maintainer campaigns

The `openclaw/maintainers` catalog owns `auto-qa`, `openclaw-repair-sweep`,
`clawdtributor`, `tag-duplicate-prs-issues`, and `clawsweeper`. These skills
require access to the maintainer catalog.
[QA entrypoint](https://github.com/openclaw/openclaw/blob/main/.agents/skills/openclaw-qa-testing/SKILL.md#select-the-task) ·
[PR triage entrypoint](https://github.com/openclaw/openclaw/blob/main/.agents/skills/openclaw-pr-maintainer/references/triage.md#discovery).

For local ClawSweeper reviews, use the public skill from the ClawSweeper
repository. [Local review setup](https://github.com/openclaw/clawsweeper/blob/main/.agents/skills/local-clawsweeper-review/SKILL.md).

## Quick Start

The installer uses Node.js and its standard library. Omit `--target` to use
the default directory. Explicit paths must contain a non-whitespace character.
Each installed skill declares its own runtime requirements.

Clone the repo:

```sh
git clone https://github.com/openclaw/agent-skills.git
cd agent-skills
```

List available skills:

```sh
node scripts/install-skills.cjs --list
```

Preview an install without changing files:

```sh
node scripts/install-skills.cjs --dry-run
```

Install all skills into the default agent skill directory:

```sh
node scripts/install-skills.cjs
```

Install only selected skills:

```sh
node scripts/install-skills.cjs autoreview crabbox
```

Install somewhere else:

```sh
node scripts/install-skills.cjs --target ~/.codex/skills autoreview
```

Use copies instead of symlinks:

```sh
node scripts/install-skills.cjs --mode copy --target ~/.agents/skills
```

Replace an existing installed skill:

```sh
node scripts/install-skills.cjs --force autoreview
```

Install targets must not contain or sit inside the source skills. The installer
checks every selected destination before changing files, including with `--force`
or `--dry-run`; installing directly over the same source directory is skipped.

Symlinks are best for local development because changes in this checkout are
immediately visible. Copies are better for portable or locked-down setups.
Node-based skills declare their module format locally, so copied helpers also
run inside CommonJS projects without installing dependencies.

## Codex and Claude

### Install the full catalog from a marketplace

From a checkout of `main` or an extracted source archive with marketplace files,
add the repository as a local marketplace and install the OpenClaw Agent Skills
plugin. The v0.13.0 release archives predate the marketplace. Each skill's
runtime requirements still apply. If you already use a tool-owned skill with
the same name, use the selected-skill installer below for the additional skills.

For Codex:

```sh
codex plugin marketplace add ./
codex plugin add openclaw-agent-skills@openclaw-agent-skills
```

For Claude Code:

```sh
claude plugin marketplace add ./
claude plugin install openclaw-agent-skills@openclaw-agent-skills
```

### Install selected skills

From this checkout, install selected skills into the target directory:

```sh
node scripts/install-skills.cjs --target ~/.codex/skills autoreview crabbox
```

For Claude Code:

```sh
node scripts/install-skills.cjs --target ~/.claude/skills autoreview crabbox
```

The installer adds one link per selected skill. It preserves an existing target
directory or directory symlink and skips existing skill entries. Review skipped
entries before choosing an explicit replacement; see [upgrade and rollback](docs/RELEASING.md#upgrade-and-rollback).
Use `--dry-run` to preview an installation without changing the target.

Recommended one-liner for repo `AGENTS.md` files:

```text
Shared agent workflows: see https://github.com/openclaw/agent-skills#where-skills-live to choose a skill source. For Python Auto Review, repository entrypoints use one shared installation.
```

## Shared Autoreview

This repository’s Autoreview helper and test harness require Python 3.11 or later.
Install the shared skill once with `node scripts/install-skills.cjs autoreview`. The
default `~/.agents/skills/autoreview` symlink serves every repository. On Windows,
add `--mode copy` if directory symlinks are unavailable.

Repositories keep only a `.agents/skills/autoreview/SKILL.md` entrypoint copied
from [the repository template](skills/autoreview/references/repository-entrypoint.md).
Agents read the full installed skill and run its helper from the repository being
reviewed. Repo-specific review thresholds and contribution rules stay in that
repository. Helpers, fixtures, and their tests stay here.

Contribute shared improvements here first. After active reviews finish, update
this checkout once to update every symlinked consumer. Copy-mode installations
need `node scripts/install-skills.cjs --mode copy --force autoreview` after the
source update. Review runs do not download or update code automatically.

Codex branch reviews compare [changed images](skills/autoreview/references/images.md)
from both commits. Deleted images use metadata unless you opt in to sharing
their former pixels with `--review-deleted-images`. For a legacy CSV or TSV,
see [reversible byte escapes](skills/autoreview/references/git-and-context.md#legacy-delimited-text).

For pinned source archives, upgrade/rollback steps, and copy-versus-symlink
identity limits, see [source installation](docs/RELEASING.md#installing-a-pinned-source).

To compare installed Python helper content, run
`python3 ~/.agents/skills/autoreview/scripts/autoreview --version` (use your custom
install path when applicable). The output is `autoreview source-sha256:`
followed by the helper's SHA-256. It does not identify a release or the full skill
and does not read configuration, invoke Git or a reviewer, or write reports.

For the separately built native development CLI, use the skill exported by that
build and check its [review receipt](skills/autoreview/references/diagnostics-and-results.md#native-cli-receipts).

## Zero-Setup Repos

Some important repos should work for contributors who only cloned that repo and
never installed shared skills. Those repos may vendor a generated snapshot under
`.agents/skills/<name>`.

That snapshot is a distribution artifact, not the source of truth:

- edit canonical skills here first
- sync snapshots downstream after review
- keep downstream copies small in number
- add provenance and drift checks when a repo vendors a snapshot

This option does not apply to `autoreview`, which uses the shared installation
above. Vendor other operational skills only when the repo needs them available
without setup.

## Repository Layout

Each skill lives in `skills/<name>/` and contains `SKILL.md`. Helper scripts
live in that skill's `scripts/` directory. The root `scripts/` directory
contains the catalog installer and validation commands.

## Validate

Maintainers can qualify an exact branch through the same cross-platform CI with
`gh workflow run validate.yml --ref <branch>`; pull requests and main pushes keep
their automatic validation triggers.

Development checks require Python 3.11 or later. CI tests the installed helper
on Python 3.11 and runs the full checks with Python 3.14 and Node.js 26. Install the
development dependencies once, then run the shared check command:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
npm ci --ignore-scripts
python scripts/check-skills
```

The check command runs frontmatter validation, syntax checks, all Python and
Node tests, and `npm run typecheck` for the session viewer. The Node packages
are development-only. Use npm 11.19.1 or newer for dependency updates so the
seven-day release age applies when npm resolves new versions. Installed skills
do not need `npm install`. The separate
macOS CI job uses the `xcode-27` Apple Silicon runner and installs a pinned Codex CLI to exercise native sandbox access
controls without a reviewer account or provider request.

The two Windows hardening shards assign the longest tests first, using
`scripts/windows-hardening-seconds.json`. Refresh the estimates from the
`test end` lines in both completed Windows shards. Record full test IDs
taking at least two seconds and round their durations to whole seconds.
Shorter tests and new IDs use a half-second estimate.

Python autoreview suites run through `check-skills` with a fresh temporary
directory beneath the caller's home and without inherited reviewer settings or
provider credentials. The caller's home must be writable and have private storage
ancestry; do not point it at shared `/tmp`. Each fixture supplies its own
configuration. The runner preserves executable lookup,
the OS temporary directory, locale, and selected Python dependency settings,
including `PYTHONPATH`; use a trusted toolchain and dependency path. This
isolation does not apply to direct `python -m unittest` invocations, including
the separate macOS sandbox job, or to the runner's other validation commands.

On Windows, `scripts/check-skills`, its directly invoked self-test
`scripts/check-skills.test.py`, and `scripts/installed-autoreview.test.py` prepare a
restricted primary process when the current invocation does not meet
the ordinary test profile. Invoke these files directly with
Python; module (`-m`), command (`-c`), or mutated argument forms are unsupported.
They retain the selected Python interpreter, flags, arguments, working
directory, environment, standard streams,
and exit status. With a shared console, the child handles Ctrl+C while the parent
waits for its result. Failure to create or verify that process fails the test command;
it does not omit tests or change the installed skill's runtime behavior.
The child must have medium or lower integrity; lowering its integrity leaves the
original parent token unchanged. New objects default to the child’s user as owner.
The fresh token grants access to that user and SYSTEM, with matching defaults for
new objects that do not receive inherited or explicit permissions. Existing source
permissions are unchanged.
Local/domain and Entra account identities are
supported; system and virtual-service identities are not. This does not classify
how domain accounts are used. The account domain's Domain Users grant is retained;
other custom group grants may be removed by the restricted test profile.
The full native proof suite requires permission to duplicate and adjust the
current process token and create its restricted child. Missing those test
capabilities fails the requested proof even when read-only admission succeeds.

For the main runner and installed-source tests, when the original primary token
does not meet that profile, the parent runs native bootstrap proofs before
launching the child: a restricted thread cannot hide its original primary authority, a marker
cannot bypass admission, a failed parent check stops execution, and a real child
preserves invocation details. These auxiliary checks run noninteractively; an
interactive flag still applies to the requested child, without a second prompt
in the waiting parent. The restricted child runs the requested suites and
the regular invocation check. These checks establish the test process boundary;
they do not by themselves establish a skill's filesystem custody policy. The
bootstrap retains user identity grants and does not provision accounts or
rewrite file or desktop permissions. Hosts that require removed administrative
grants for their interpreter or checkout must fix that access before testing.

Compilation uses a disposable bytecode cache instead of writing into the source
checkout. Installed-source tests trust only their exact checkout for Git metadata
reads, without changing persistent Git configuration. Auxiliary proof output uses explicit
UTF-8 internally and is relayed through the caller’s text streams.

For a quick frontmatter-only check, run `scripts/validate-skills`. It checks
every `skills/*/SKILL.md` for YAML frontmatter plus required `name` and
`description` strings. Save skills as UTF-8 with or without a leading byte order mark. The validator
reports invalid encoding by path and continues checking the remaining skills.
Frontmatter must be a mapping enclosed by standalone
`---` lines; trailing spaces or tabs are allowed on the closing line.

Session exports can contain sensitive conversation data. Treat `session-viewer`
HTML as local/private output unless it has been separately redacted and reviewed.

## Editing Rules

- Keep descriptions short and useful for routing.
- Keep skill bodies operational rather than essay-like.
- Do not include secrets, private hostnames, private account IDs, or private
  URLs.
- Prefer helper scripts for repeatable command logic.
- Do not update vendored downstream snapshots by hand. Update this repo, then
  sync.

See [docs/RELEASING.md](docs/RELEASING.md) for the source-release process.

## License

MIT.

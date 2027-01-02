# Changelog

## Unreleased

- Highlight session viewer search matches that contain quotes, angle brackets or ampersands, and keep searches such as `amp` from showing raw HTML entities.

## 0.14.0 - 2026-12-31

- Install the full catalog through repository marketplaces for Codex or Claude Code.
- Package the OpenClaw icon with every skill.
- Explain which Auto Review, Beam, and Crabbox installs to use and how to switch sources without conflicting skill names.
- Install Beam from its own repository. The v0.13.0 source archives retain the previous catalog sender.
- Install Crabbox from its own repository. The v0.13.0 source archives retain the previous catalog copy.
- Prepare the legacy locales that Team Handoff tests require during release validation.

## 0.13.0 - 2026-12-29

**Highlights:** Team Handoff now runs without Python. The catalog shows where to find shared and tool-owned skills, and the release guide explains which Python version each documented Autoreview pin requires.

- Tell each Autoreview pass that the helper verifies the Git scope. Document how to read the separate native CLI’s build and scope receipts.
- Team Handoff now uses Bash and Node.js for previewing, creating, inspecting and archiving shared Gateway sessions. The installed command and existing profiles work without Python. Before upgrading a legacy message-file installation, follow the [Team Handoff prerequisites](skills/team-handoff/SKILL.md#requirements).
- Use the catalog's [Where skills live](README.md#where-skills-live) section to find shared and tool-owned workflows.
- Check the Python requirement for your pinned Autoreview source in the [release guide](docs/RELEASING.md#installing-a-pinned-source). The current source requires Python 3.11 or later, and `v0.9.1` supports Python 3.10.
- Run release tests against the verified source commit. (#480)
- Give Dependabot a seven-day cooldown for routine Python and Actions updates. Use one Pillow pin for validation and installed-source checks.

## 0.12.0 - 2026-12-22

**Highlights:** Autoreview now compares both versions of modified images and can review legacy CSV and TSV files as text. The Unix installer works again on current Node.js versions. Missing or blank scope and path values are rejected early.

- Compare both versions of modified PNG, JPEG and WebP files in Codex branch reviews. Use `--review-deleted-images` to inspect removed images as well.
- Distinguish non-UTF-8 text from binary changes in Autoreview and support reversible byte escapes for legacy CSV and TSV branch diffs with `--escape-non-utf8`. Thanks @mdsakalu. (#467)
- Fix the Unix installer treating its own path as a skill name on recent Node.js versions.
- Reject missing or blank scope and path values before installation, review, export or handoff. Fix top-level help for Team Handoff and the skill validator.

## 0.11.0 - 2026-12-22

**Highlights:** Autoreview uses less memory on large diffs and now requires **Python 3.11 or later**. Development dependency updates exclude npm releases less than seven days old.

- Reduce Autoreview memory use for large diffs and evidence by spooling complete inputs privately and sending one prompt at a time. (#217)
- Require Python 3.11 or later for Autoreview, its test harness and development checks so all supported versions can use Pillow 13.
- Use configured Codex providers with stream idle timeouts and stop waiting when Codex reports a missing sign-in. Thanks @daniel-lxs. (#471)
- Review repositories with nested linked worktrees on Git 2.34, including paths with spaces or newlines. Thanks @finn-atlas. (#470)
- Require npm releases to be at least seven days old when resolving development dependencies.

## 0.10.0 - 2026-12-21

**Highlights:** Install shared skills with Node.js on macOS, Linux and Windows. Security fixes hide recognized credentials in transcript previews and protect exported files.

- Install shared skills with Node.js on macOS, Linux and Windows. Listing, previewing and installing skills no longer require Python.
- Omit messages with recognized credential assignments, headers and sensitive links from local transcript previews. Exports now require a fresh output path and use owner-only permissions on POSIX. Thanks @TheAngryPit. (#445)
- Add `proof-video` for measured screenshot annotations and captioned video evidence.
- Review committed `.json.gz` changes as decoded text with the same limits and Git provenance as compressed SQL. Thanks @keithce. (#432)
- Compare two sets of Autoreview instructions on the same commits with the review harness’s `--replay` option. Thanks @daniel-lxs. (#441)
- Preserve the order of Claude messages, thinking, tool calls and results in all session viewer modes. Thanks @dcaayushd. (#459, #460)
- Preserve literal URL markers alongside links in Beam snapshots. Thanks @5UM-4N, @vashisht-k and @Kanzlemar. (#449, #450, #452)
- Reject invalid transcript character limits before reading a session or replacing output.
- Accept UTF-8 skill files with a leading byte order mark and report invalid encoding without skipping later files. Thanks @dcaayushd and @gee-46. (#436, #437, #451)
- Keep the test runner working when the macOS temporary directory is a symlink. Thanks @JYunth. (#440)
- Update validation and release tooling to Node.js 26.15.1 and check all push CI results before publishing source archives. (#453, #461)

## 0.9.1 - 2026-12-12

**Highlights:** Autoreview now respects GPT-6.3 Astra's effort and speed limits. Security fixes keep raw Codex events out of failure diagnostics and protect other callers' leases during cleanup.

- Validate GPT-6.3 Astra review effort before preparation and use Standard instead of unsupported Ultrafast or Flex, without changing the GPT-6.2 Sol default.
- Keep raw Codex events out of failure diagnostics and preserve structured errors behind long warnings. Thanks @igorzaika. (#424)
- Require task-owned allocation evidence before lease cleanup; refusal messages may identify another caller's lease. Thanks @daniel-lxs. (#433)
- Allow exact-branch cross-platform validation when a fork event does not start the normal checks.
- Refresh pinned Node setup and CodeQL actions and Codex sandbox tooling while retaining the Python 3.10 optional-dependency floor.

## 0.9.0 - 2026-12-09

**Highlights:** Review committed SQL gzip changes, preserve Codex credential refreshes, and safely handle workspace-owned temporary storage.

- Review bounded committed SQL gzip changes as decoded text with exact blob provenance, while retaining unsupported-mode and malformed-archive refusals. Thanks @r-wa. (#390)
- Preserve Codex sign-ins and token refreshes during file-auth reviews by using a runtime symlink instead of a hard link; stop safely when symlinks are unavailable. Thanks @coygeek and @Kaspnov. (#408, #415)
- Default Autoreview's Codex reviewer to GPT-6.2 Sol with a one-time GPT-6.1 Sol access retry; preserve explicitly selected models and permit the validated configured-provider retry for subscription model refusals. (#397)
- Run Autoreview safely when inherited temporary storage is inside the reviewed workspace, using a private external review directory without changing the caller environment. Thanks @daniel-lxs. (#423)
- Add a controlled capture-memory measurement and scanner-free acceptance contract for the streaming follow-up; current review buffering remains unchanged. (#217)


## 0.8.0 - 2026-12-05

**Highlights:** Keep filenames out of Beam snapshots, preserve Autoreview failure diagnostics and skill sources, and strengthen sandbox security checks.

- Omit delivered filenames from Beam snapshots. File placeholders show the size when available.
- Run existing Beam publishing commands and hooks through a compatible installed native Beam executable, preserving their source IDs, receipts and journal.
- Preserve Codex failure messages from structured stdout when stderr also contains warnings. Thanks @saariuslystoned and @coygeek. (#403, #404)
- Preserve skill sources during forced installs through case-insensitive path aliases, including nested and containing destinations. Thanks @dcaayushd. (#418)
- Fail Linux Codex preflight when the selected installation cannot re-execute inside the read-only tool sandbox, preventing a review with broken tool access without broadening filesystem permissions. Thanks @vrknetha. (#395)
- Reduce Autoreview prompt framing overhead without dropping evidence or changing review limits. Preserve exact prompt bytes across text input and Amp files, avoid growth in raw or JSON-encoded requests, and prefer complete plans within the requested pass count.
- Accept ordinary-path findings with shape-valid extra source attribution by clearing that attribution, while retaining strict mixed-source provenance validation and the raw provider report. Thanks @kesslerio. (#377, #387)
- Reject unsupported `none` and `minimal` reasoning efforts for explicitly selected GPT-6.2 Sol/Astra before preparing review evidence; keep the default model and access-only retry policy unchanged. Thanks @coygeek. (#396)
- Document per-skill Codex and Claude installations with the native installer, preserving existing skill directories and skipping existing entries.
- Execute Autoreview entrypoints directly in POSIX examples so compatible wrappers work; retain explicit Windows launch instructions. Thanks @finn-atlas. (#414)
- Update validation and release checks to Node.js 26.14.0 and native sandbox checks to Codex CLI 0.174.0, retaining the Python 3.10 installed-helper floor.
- Update the development YAML parser to PyYAML 6.0.4 while preserving the Python 3.10 installed-helper floor.

## 0.7.0 - 2026-11-15

**Highlights:** Hand off conversations with Beam by default, control Autoreview authentication fallback and prompt budgets, and harden the Codex login probe against inherited startup hooks.

- Make `beam publish` hand the conversation to Team by default, with `--snapshot` for read-only shares and a clean snapshot fallback (source kept active) on receivers without handoff support. Hooks still publish snapshots only.
- Show `[Beam asset omitted: …]` placeholders for images, pasted screenshots and delivered files instead of dropping them silently; no asset bytes, paths or URLs are uploaded.
- Stop redacting calendar dates such as `2026.12.06` as phone numbers.
- Add `BEAM_STATE` to select the local handoff store, and isolate Beam tests from the real store.

- Resolve Agent Transcript and Team Handoff commands from their installed skill directories. Keep Crabbox E2E guidance conditional on the requested or consumer-required proof scope.
- Avoid installing or caching the development typechecker in Python-only CI validation groups; retain typechecking in the full and core groups.
- Make `autoreview --no-web-search` explicitly disable Codex web search instead of leaving cached search enabled.
- Add `autoreview --codex-no-fallback` to keep reviews on the selected Codex model and authentication route, refusing model or configured-provider substitution while preserving native recovery within that route.
- Recognize current Codex terminal refresh-token messages, preserving configured-provider recovery by default and sanitized refusal when fallback is disabled.
- Add an explicit Autoreview `--max-prompt-bytes` planning budget for complete required context, keeping the 512,000-byte default, intact inputs, pass limits, and reviewer isolation unchanged. Native handoffs check all encoded requests against their existing transport limit before publishing any pass.

- Pin the shared source-release workflow to a reviewed commit with complete release listing and exact-byte draft retry checks.
- Run Autoreview's Codex `login status` probe with the reviewer's filtered environment, keeping the operator's login and Codex home while dropping `NODE_OPTIONS`, other startup hooks and `PATH` entries inside the reviewed checkout. Thanks @karstenevers. (#368)

- Update validation and source-release tests to Node.js 26.13.1 and native sandbox checks to Codex CLI 0.169.0 while retaining the Python 3.10 installed-helper contract.

- Recognize named companions of numbered RFCs as regular tracked source while preserving credential-storage, symlink and gitlink refusals. Thanks @russellb. (#367)

- Distinguish unsupported binary assets from malformed supported images in Autoreview diagnostics without changing refusal behavior. Thanks @saariuslystoned. (#386)

- Preserve local Autoreview source attribution for partially staged files beside Git type changes, while continuing to omit sensitive symlink content.

- Update the development Node.js types to 26.6.6 while retaining Node.js 26 and the Python 3.10 installed-helper contract.

- Retain the platform timeout for CodeQL instead of imposing a shorter scan budget.

- Scan main daily with CodeQL while preserving pull request and manual scans and the existing skill validation and release gates.

- Pin the Linux installed-source helper check to Python 3.11.18 for its patched certificate trust, while retaining the existing compatibility matrix. Thanks @joshavant. (#341)

- Check report output readiness before starting Autoreview, preserving existing reports and refusing unusable destinations early. Thanks @JeanFrancoisGagne.
- Run native macOS sandbox and Git-boundary CI checks on the `xcode-27` Apple Silicon image.

## 0.6.0 - 2026-10-18

- Allow release tags signed by @vincentkoc's registered SSH signing key alongside the existing release signer.

- Wait for owned Windows reviewer processes after successful tree termination, preserving deadline cleanup and exit-status collection.

- Review submodule gitlink additions, bumps and removals as exact pin metadata with selected `.gitmodules` URLs, preserving isolated Git/authentication and explicit upstream-code scope.

- Run OpenClaw reviews through restricted agent execution, preserving canonical capture and validation with a bounded sandbox handoff; clarify yielding and process ownership. Thanks @shakkernerd. (#323, #325, #326)
- Document independent Copilot subagent reviews when the Codex CLI is unavailable, keeping model access separate from local CLI availability. Thanks @shanselman. (#324)

- Prevent both PowerShell review launchers from importing unrelated modules while searching for Python. Qualify copied source archives on Python 3.10/3.11 and native Windows PowerShell, including real optional Pillow/tomli branches without model calls.

- Document pinned source installation and explicit upgrades/rollback; cover copy/symlink replacement, external state preservation, and installed Autoreview help without changing installer behavior.

- Add optional Autoreview preflight summaries for clean committed branch reviews, preserving native reports, status, and exit codes without another model call or GitHub write.
- Add `autoreview --version` to identify the executing helper's source bytes without review preparation, configuration reads or output changes.

- Preserve existing output files during Autoreview dry runs, including when target selection or preflight fails; real reviews still clear stale status before starting.

- Make this repository's ClawSweeper reviews opt-in for maintainer PRs and issues, with a one-time reminder; clarify when agents should request hosted reviews in the shared Autoreview skill.

- Isolate Autoreview's configured command-auth provider from subscription credentials so an expired subscription cannot break a working direct-provider retry.

- Accept and project `supports_websockets` on Autoreview's named command-auth OpenAI route, so reviews use the Responses WebSocket transport instead of re-uploading the full prompt on every step.

- Skip Autoreview's first Codex subscription attempt when a local login-status probe confirms no login and a validated configured provider is available; keep subscription-first behavior on probe errors or timeouts.

- Keep Autoreview's Codex subscription route first, allow 401 recovery before stopping repeated or definite authentication failures, and retry once on the operator's validated configured command-auth provider.

- Tighten Crabbox instructions and shared review references into terse wording while preserving rules, examples, commands, and anchors.

- Shorten Autoreview and Crabbox's core instructions, move specialized guidance to on-demand references, and make CI/local-first proof with immediately available boxes explicit.

- Default Autoreview's Codex reviewer to medium reasoning on the Ultrafast tier; `--thinking`, `--codex-speed`, their environment variables, and a raw `service_tier` override still take precedence.

## 0.5.0 - 2026-10-11

**Highlights:** Start shared Gateway worktree sessions with the new team-handoff skill, use Ultrafast Autoreview, and share one review installation across repositories.

- Add `team-handoff`: start a worktree session on a shared OpenClaw Gateway behind Cloudflare Access as the operator's own identity in one `sessions.create` request, with status/archive helpers and an opt-in SSH operator fallback.
- Accept `ultrafast` for Autoreview's `--codex-speed` and `AUTOREVIEW_CODEX_SPEED`, sending Codex the Ultrafast service tier when the active model catalog lists it.
- Use one shared autoreview installation across repositories through thin Markdown entrypoints instead of vendored implementations and tests.
- Weigh Autoreview findings by likelihood, impact, and fix complexity: the reviewer skips theoretical races and rare recoverable edge cases, and callers may decline unlikely findings with a stated tradeoff.
- Skip inaccessible executable search candidates during Autoreview preflight while preserving explicit executable selection and repository-path rejection. Thanks @vincentkoc.
- Preserve Crabline's Windows review launcher, Python 3.10 interpreter probing, complete malicious-fixture expectations, and harness cleanup failure reporting in the canonical skill. Thanks @vincentkoc.
- Update development Node.js types to 26.6.5 and the native macOS sandbox-test Codex CLI to 0.162.1.
- Update development Node.js types to 26.6.4 and the native macOS sandbox-test Codex CLI to 0.160.1.

## 0.4.0 - 2026-09-30

**Highlights:** Review with GPT-6.1 Sol by default, with early effort validation and an access-only GPT-6 Sol retry.

- Default Autoreview's Codex reviewer to GPT-6.1 Sol at high reasoning, reject unsupported efforts before preparation, and retry GPT-6 Sol only on account-access failure while preserving explicit older-model behavior. Thanks @coygeek.

## 0.3.0 - 2026-09-30

**Highlights:** Review deleted binary assets safely, with stronger result validation and reviewer deadlines.

- Review deleted binary assets as Git deletion metadata in local, branch, and commit reviews, while preserving added-image review and refusing unsupported binary content changes. Thanks @roboclaw-bot.
- Reject invalid final Autoreview terminal results without reusing earlier reports, and keep validated output paths consistent through status cleanup and atomic report publication.
- Refuse Autoreview output symlinks inside the reviewed repository even when their referents are outside, preserving repository entries and stale status on validation failure.
- Keep Autoreview's configured reviewer deadline active after streamed output closes, so a still-running reviewer cannot overrun the limit and return a successful review.
- Preserve literal Unicode separators inside Autoreview JSONL records so final reports remain authoritative and valid Amp streams are accepted.
- Reject invalid Amp model names during Autoreview dry runs with the same provider/model diagnostic used for execution.
- Preserve feasible Autoreview partitions when intact context leaves less room than the estimated continuation reserve, while retaining complete evidence and the prompt limit.
- Reject colliding Autoreview JSON and human output entries before review, while preserving separate symlink and hardlink destinations when no status sidecar is requested.
- Refuse Kimi reviews and dry runs before startup until a private prompt input channel is supported, preventing review bundles from entering process arguments without silently changing engines.
- Reject invalid Autoreview priority environment defaults before preparation or reviewer startup, while preserving explicit priority overrides.
- Normalize absolute in-repository Autoreview finding paths without losing other findings, while preserving literal filenames and refusing traversal and outside paths. Thanks @kennykankush.
- Update the native macOS sandbox-test Codex CLI to 0.159.3.

## 0.2.0 - 2026-09-24

**Highlights:** Native image review, committed source context, and more efficient multi-pass reviews.

- Review added single-frame PNG, JPEG, and WebP assets in Codex branch reviews through native image attachments, with pinned bytes and per-pass manifests. Thanks @mgunnin.
- Add Autoreview `--source-context-file` to keep explicitly selected committed source intact in every pass, with the existing provenance, mutation, path and finding-scope guards and unchanged prompt limits.
- Add Autoreview `--source-context` for complete source bytes bound to the reviewed commit and blob, with validated same-role deduplication and strict credential-path and mutation guards, without expanding finding scope or changing generic evidence restrictions.
- Reduce repeated Autoreview evidence without increasing passes or dropping change/evidence coverage; show planned work, add an explicit preflight pass budget, and aggregate observed Codex usage across passes and access retries with incomplete telemetry marked as a lower bound.
- Keep complete Autoreview evidence in every change partition when it leaves sufficient change space, before splitting datasets or optimizing their allocation; preserve feasible terminal plans when batch framing cannot fit.
- Update Autoreview’s default Codex model and account-access-only fallback; preserve explicit model choices and validate supported reasoning levels.
- Prefer OpenAI/Codex before Claude when choosing an Autoreview engine, including independent second opinions; retain explicit user choices and require a concrete Codex availability failure before switching.
- Split Windows skill validation into core, hardening, and boundary jobs while retaining the complete default check sequence and existing job timeouts.
- Split Windows Autoreview hardening validation into two deterministic test-ID shards, preserving the full test union, aggregate local commands and existing job timeouts.

## 0.1.0 - 2026-09-22

**Highlights:** Safer Git collection and installation, explicit review completion, and reusable review and session workflows.

- Prevent checkout-controlled Git execution during Autoreview PR-base discovery and collection; refuse executable conversion before review while preserving local diffs that need no converter and committed branch/commit reviews.
- Refuse installer destinations that overlap source skills before any mutation, preventing recursive installs and source deletion with `--force`.
- Keep unfinished Autoreview assessments incomplete while retaining validated provider observations and existing public report contracts. Thanks @vincentkoc.
- Preflight Autoreview Git within 10 seconds, honor a trusted `AUTOREVIEW_GIT` override and macOS `DEVELOPER_DIR`, and accept absolute in-repository prompt files with existing evidence safeguards.
- Validate requested reasoning levels before Autoreview preparation and keep source instructions subordinate to the noninteractive review contract. Thanks @coygeek.
- Support launcher-provided authenticated HTTP/SOCKS proxies in Autoreview, preserve external transport trust settings, and redact proxy credentials from diagnostics and reports without changing reviewer isolation. Thanks @fuller-stack-dev.
- Fix Claude reviewer startup when the CLI truncates piped help output, while retaining mandatory isolation checks. Thanks @phyrexia.
- Add opt-in Autoreview `--status-output` to distinguish unavailable reviewers from clean, adverse, filtered, and incomplete reviews without changing existing report JSON or exit codes. Thanks @coygeek.
- Provide shared Autoreview, Crabbox, behavior-validator, handoff, readme-standard, agent-transcript, session-viewer, and Beam workflows, with selectable symlink/copy installation and cross-platform skill validation.
- Reject malformed frontmatter closing delimiters and report non-mapping YAML values accurately during skill validation.
- Run explicitly requested reviews through isolated Codex, Claude, Amp, Pi, or Kimi engines, with structured findings, scoped attribution, progress, streaming diagnostics, dry-run preflight, and optional process deadlines.
- Preserve complete Autoreview source and evidence without file or count caps, partitioning oversized inputs across review passes without truncation or partial-clean success.
- Preserve base/index/working-tree source identity, literal paths, empty-source anchors, raw Git parents, and directory transitions; honor explicit local bases and normalize Git diff presentation.
- Honor trusted global Git `core.autocrlf` during Autoreview selection while preserving local overrides, attributes, source bytes, and protected Git execution.
- Respect an explicit Git `HOME` without evaluating an unavailable Windows platform-home fallback.
- Remove the external TruffleHog requirement from Autoreview; keep isolated reviewer credential checks and leave any pre-send scanning to the caller. Thanks @Patrick-Erichsen.
- Keep reviewer input, authentication, temporary files, and tools isolated; protect captured evidence against mutation and topology changes, and confine macOS reviewer scratch access.
- Allow explicit trusted OpenAI Responses route projection through Autoreview's existing Codex config override, retaining native provider defaults, isolated catalogue snapshots, and trusted caller HOME only for selected POSIX authentication helpers.
- Preserve Unicode and control characters in Autoreview's Codex configuration overrides and isolated Kimi TOML configuration.
- Preserve provider conclusions, rejected findings, and distinct mixed-source claim variants; distinguish filtered and incomplete reviews from a scoped-clean result.
- Publish redacted coding sessions through Beam's authenticated read-only catalog; accept readable and named share URLs, ignore persisted agent messages, and keep transcript items within receiver limits.
- Let Beam discover exact-limit session stores, retry short transcript/metadata reads, and stop publication on unexpected EOF.
- Make agent transcripts explicit-request-only and trim before previews or publication, retaining native hosted-session sharing and partial-source notices.
- Bound agent-transcript session reads to 8 MiB and disclose partial source content in render, preview, append-body, and HTML output. Thanks @SebTardif.
- Retry short agent-transcript reads and fail on unexpected EOF before rendering or scoring incomplete session content.
- Bound agent-transcript `find` and `html` discovery to 20,000 session files, with an integer override and correct exact-limit handling. Thanks @SebTardif.
- Add opt-in session-viewer head/tail reads with `--max-read-bytes`, preserving complete exports by default and showing escaped truncation warnings; retry short reads and fail on unexpected EOF. Thanks @SebTardif.
- Normalize session-viewer metadata and timestamps, improve searchable local HTML exports, and avoid the Windows shell when opening an export.
- Make Crabbox guidance portable and provider-neutral while preserving source-trust, remote-proof, and cleanup ownership boundaries.
- Pin validation actions and Node.js 26, share reproducible Python/Node checks across local development and CI, typecheck the session viewer, and exercise native macOS sandbox controls alongside Linux/Windows regression coverage.
- Declare the repository's native Node helpers as ES modules to avoid loader warnings when running from a development checkout.
- Keep copied Beam, agent-transcript, and session-viewer helpers runnable inside CommonJS projects with skill-local module declarations.

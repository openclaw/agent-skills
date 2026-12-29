# Diagnostic and result guidance

Exit codes, result interpretation, finding decisions:
[SKILL.md](../SKILL.md#diagnostics-and-results).
Read for output-path edge cases, machine status, usage accounting, local stage observation.

## Compare review instructions

From the reviewed repository, run
`python3 "$HOME/.agents/skills/autoreview/scripts/test-review-harness.py" --replay cases.json`.
In PowerShell, use `test-review-harness.ps1 -Replay cases.json`.
Supply a trusted local plan like this, replacing the example IDs with full commit IDs.

```json
{
  "old": "",
  "new": "Trace what the next user action sees while background work is pending.",
  "cases": {
    "0123456789abcdef0123456789abcdef01234567": ["duplicate delivery"],
    "abcdef0123456789abcdef0123456789abcdef01": []
  }
}
```

Use a squash or individual commit with its parent available locally. For a known
miss, pick the revision before the fix. Commit mode includes the commit message.
Check it for spoilers. An empty prompt uses the stock instructions. Each case
runs both additional prompts through Codex at P0–P3 with web search and helper
fallback disabled. Each must fit one pass so different prompt lengths cannot
split the patch differently. Replay never fetches or switches branches.

Each pair prints both reviews and one JSON comparison. Expected strings stay
out of the prompts. Replay checks each substring against the decoded title,
body, file path, priority and category of each finding, ignoring case.
`matched_text` can include a path alone, and `unmatched_text` can include a
paraphrase. Read the findings to decide which defects each review caught.
Use an empty list for a control and check the finding count. Exit zero
means the comparisons completed. An unfinished or failed review stops the run
without scoring that pair.

## Local stage diagnostic

- Observe first streamed Codex process: `--engine-stage-dir /outside/repo/fresh-private-directory`
  + `--stream-engine-output`.
- Create/exclusively hold fresh mode-`0700` directory on responsive local POSIX
  storage. Helper neither creates it nor overwrites `engine-stage.json`.
- No observation for other engines, buffered output, dry runs; no environment
  variable activates it.

- Sidecar: only closed booleans/enums, ≤4096 bytes; local launch, read, parser,
  display, first-process terminal observations. Retries/passes never update it;
  terminal state can differ from review outcome.
- `spoofable` always true; `provider_receipt`/`acceptance` always false.
- Missing/false = unknown, not provider activity, native initialization, acceptance.
  Redaction wrapper leaves flushed-display observations unknown.

- Ordinary observation/persistence failures preserve primary result. Persistence
  rejects repository paths, symlinks, unsafe ownership/permissions, existing names.
- Failed cleanup may leave private `.engine-stage.partial` or unresolved closure;
  retain custody when clearing it. Never retry ambiguous closes.
- Cancellation propagates; cleanup cancellation can replace pending exception
  after remaining attempts.
- Assumes ordinary descriptor acquisition/assignment, trusted caller custody,
  responsive storage; not hostile same-user interference, concurrent descriptor
  reuse, arbitrary interruption, network/stalled filesystems, crash durability.
- No change to report, usage, deadline, exit, isolation rules.

## Results

- All output paths must be outside repo as both final entries (resolve parent
  symlinks) and resolved referents.
- Without `--status-output`: human/JSON outputs must name distinct final entries;
  distinct symlinks/hardlinks may share existing referent (publication replaces entries).
- Status enabled: all resolved referents must differ; refuse hardlink aliases.
- Conservatively refuse case-only/Unicode-normalization aliases on every platform.
- Tilde/relative paths expand once, anchored to invocation directory.
- Atomic writes replace final symlink; never modify its target.
- After path and alias checks, probe report parents for file creation, writing,
  and atomic replacement before target selection or reviewer startup. Existing
  reports remain untouched; missing parents are not created. This checks current
  storage readiness, not capacity or permissions for a later report write.
  Existing read-only Windows report entries are refused before the probe.

- Event streams: non-null `structured_output` must contain report object;
  only absent/null permits `result`. Last terminal event authoritative.

- `--status-output /outside/repo/status.json`: versioned outcome; validated
  `--json-output` report format unchanged. Completed status values:
  `scoped-clean`, `findings`, `filtered`, `incorrect`, `incomplete`.
- Launched reviewer fails or returns invalid output: `reviewer_unavailable` (exit 1).
- A handled signal while configuring or running reviewers publishes `interrupted`,
  with `reason: interrupted`,
  `report_produced: false`, `signal_number`, and exit code `128 + signal_number`.
  `reviewer_exit_code` stays null: the signal was received by the helper, not an
  observed reviewer exit. Owned-child cleanup still runs; this is no review verdict.
- Failed later pass never publishes partial report.

```json
{
  "schema_version": 1,
  "status": "reviewer_unavailable",
  "exit_code": 1,
  "engine": "codex",
  "report_produced": false,
  "reason": "engine_failed",
  "reviewer_exit_code": 124,
  "timed_out": true
}
```

- Unavailable reasons: `engine_failed`, `invalid_report`, `runtime_validation_failed`;
  completed reviews use null.
- Runtime validation: Amp post-launch isolation attestation/private-result check
  refused output, not transient-provider failure.
- `reviewer_exit_code`: retained last process code (possibly zero for rejected
  output), otherwise null. `timed_out`: helper's deadline, not merely process exit 124.
- Inspect status independently of `--expect-findings` exit changes.

- Unfinished assessment: keep validated observations with `incomplete`, exit 2,
  `report_produced: true`, even with findings. Never publish private completion field.
- Missing/invalid completion: invalid report, not unfinished.

- Status contains no logs, prompts or findings. OpenClaw status may include
  `effective_models`, the unique provider/model identities observed in validated
  terminal responses; rejected or missing identities are not recorded. Other
  engines' status fields are unchanged.
- Bounded display-safe stderr diagnostics + command-auth suppression stay enabled.
- Codex failures include structured stdout error messages alongside stderr warnings;
  command-auth and recognized authentication failures still suppress raw diagnostics.
- Use a fresh status path for real reviews: after argument/path validation, remove
  old status before target selection.
- Dry runs validate output paths but do not create, replace, or remove output files.
  Any existing status belongs to a prior invocation, not the dry run.
- Preflight/pre-launch isolation refusals, source mutations, interruptions outside
  reviewer execution, and output failures may produce no new status. Absence never
  means a clean verdict.

### Native CLI receipts

The separately built [native development CLI](https://github.com/openclaw/autoreview)
uses its own exported skill. In a real CLI run with `--status-output`, it can
record `build` with the executable SHA-256 when readable, and `reviewed_scope`
with the captured mode, available base and head, and source-evidence SHA-256.
Compare the executable with `--build-info` and the recorded commits with the
intended range. Use the terminal `status` for the outcome. Build and scope are
self-reported and can be absent when capture fails or the run ends early.

## Preflight summary

`--preflight-output PATH --preflight-repo owner/repository` writes one raw
`openclaw-preflight:v1` comment, at most 4096 UTF-8 bytes. The explicit repository
is a caller claim about the target, never inferred from a fork's remote.
Only a clean, nonempty branch range is supported, including `auto` when it
selects a branch. Base and head identify the actual captured merge-base and
commit; local/index/working-tree mixtures are not relabelled as commits.

The deterministic summary includes the selected priority, native status, and
known accepted/filtered/incomplete counts. Priorities below the selected threshold are not assessed.
Validated `incomplete` maps to `partial`; other validated outcomes map to
`complete`, including findings and incorrect verdicts. Neither means clean.
The descriptive `source-<12 hex>` version fingerprints the helper file; it is
not a released package version or trusted execution evidence.

The output follows the same external-path/atomic-write rules as native reports,
with distinct destinations outside the engine-stage directory. A prior block is removed before review. No safe
validated outcome, source drift, or unavailable reviewer means no new block.
An export failure after native publication warns on stderr and leaves the native
report, status, and exit unchanged. Check that the new file exists before sharing.
The helper does not attach, upload, fetch a report, or bypass hosted review.
Summary JSON carries no model prose, source text, report hash, roles, or usage.

## Usage

- Codex collects usage with live display on/off. Reports, status, terminal summary:
  process attempts; reported, unknown, partial counts; `complete`; observed token totals.
- Each attempt contributes last valid cumulative snapshot once, including access
  retries + failed passes. Retry policy: [engine options](engines.md).

- Cached input/reasoning output: subsets, not extra totals.
- Counts: observed tokens, not billing estimates or cache-hit promises.
- Missing telemetry (including all-zero defaults without sample): unknown, never
  measured zero. `tokens: null`: no usable totals; incomplete totals: lower bounds.
- Interrupted runs retain usage in the [metadata-only status](#results)
  when interrupted during reviewer execution, and print it when output remains
  available. They publish no review report; interruptions outside that phase may
  leave no status.
- Other engines do not aggregate usage.

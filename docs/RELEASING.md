# Releasing

This catalog distributes skills and helper scripts directly from Git. Its private
npm manifests are development tooling, not registry packages. `release-source.yml`
runs the catalog checks and publishes frozen-commit source tar/zip archives with
the exact changelog notes, inventory, and `SHA256SUMS`. Independent push CI must
also pass Linux, Windows, and native macOS sandbox checks.

The `Release` workflow calls the shared OpenClaw archetype at the commit pinned in
`.github/workflows/release.yml`. It
requires a protected `main`, matching version metadata, a dated changelog section,
and successful independent **push** CI on the exact release commit. It verifies
SSH-signed annotated tags against `.github/release-allowed-signers` and rejects
moved tags or multiple releases for the same tag. It can complete a compatible
draft without overwriting assets; unexpected assets or bytes that differ from the
frozen payload are refused. An existing published release is a read-only success
only when its notes and complete asset set match the frozen payload exactly.

Prepare the version and dated `## X.Y.Z - YYYY-MM-DD` changelog section in a PR,
retain `## Unreleased`, and merge only after CI and review. After explicit release
authorization, create and push an SSH-signed annotated `vX.Y.Z` tag at that merged
commit using an allowed signing key. Tag pushes publish through Actions; manual
GitHub Release creation is retired. A live dispatch cannot create a missing signed
tag: create the signed tag first.

For a no-publish rehearsal, dispatch `release.yml` on current `main` with a version
that already has a dated changelog section and `dry_run=true` (the default):

```sh
gh workflow run release.yml --ref main -f version=0.5.0 -f dry_run=true
```

The rehearsal exercises current protected main, even when the version already has
an older tag. It creates no tag, release, or registry publication. Inspect every
job and the retained verification artifacts before release. Real releases never
move a tag or overwrite an existing version.

Update `.release-version`, `plugin.json`, and `.claude-plugin/plugin.json` with
the changelog version in each release preparation PR.

Release archives from v0.14.0 include the repository marketplace manifests and
OpenClaw icons. Use the
[marketplace install steps](../README.md#install-the-full-catalog-from-a-marketplace)
to test a checkout of `main` or an archive with marketplace files. For a public
directory review, package the target manifest, skills, referenced assets, and
license separately. The [OpenAI directory ZIP](https://developers.openai.com/plugins/deploy/submission-errors#zip-structure-and-limit-errors)
accepts regular files and directories. Include the regular per-skill icon files
referenced by metadata and omit their source symlink aliases.

The release tests use the official Node.js Linux x64 archive. When changing
the Node.js version in validation, update `node_version` and `node_sha256` in
`release.yml` together. Verify the archive digest against the release’s
`SHASUMS256.txt` on nodejs.org. This keeps runtime setup independent of the
seven-day minimum age for npm dependency resolution.

## Installing a pinned source

Keep the verified source archive and its extracted directory outside the project
being reviewed. Record its tag, resolved commit, and archive checksum before
installing. A tag names a release; a commit pins the source. `.release-version`
alone does not identify a commit: unreleased changes can retain the last version.
Autoreview's `--version` prints `autoreview source-sha256:` followed by the hash
of the executing helper. This identifies helper bytes, not a release or full skill.

Install only the desired skill from the retained source:

```sh
node /path/to/releases/agent-skills-current/scripts/install-skills.cjs \
  --target /path/to/shared-skills autoreview
```

These commands also work after a ZIP extraction that drops executable bits.
For archives through v0.9.1, use `python3 scripts/install-skills`
(`python scripts/install-skills` on Windows) from that release directory.

The default symlink retains the source location. Resolving the installed link
identifies that directory, whose root contains `.release-version`. Keep the
directory available and unchanged while it is installed. Copy mode installs only
`skills/autoreview`, including its helper, PowerShell launcher, and references;
it omits the root `.release-version`. For copies, retain the source identity and
compare installed files with that source. The helper's `--version` can confirm its
content hash, but does not establish archive or release provenance. Neither mode
verifies a release signature for you.

Use the Python version required by the pinned source. The current Autoreview
helper requires Python 3.11 or later. The minimum for `v0.9.1` is Python 3.10.

Run the helper from the Git project being reviewed, not from the source archive:

```sh
cd /path/to/project
python3 /path/to/shared-skills/autoreview/scripts/autoreview --help
python3 /path/to/shared-skills/autoreview/scripts/autoreview \
  --mode local --engine codex --dry-run
```

On Windows, use `python` or the installed `scripts/autoreview.ps1` launcher.
Both PowerShell launchers search native Python applications without importing
PowerShell modules for missing candidates. They try `py -3`, `python3`, then
`python`.
Existing native flags, executable selection, and trust checks still apply.
Help does not contact a model. Dry-run checks source preparation and local
executable capabilities; it does not prove model access or sandbox execution.

## Upgrade and rollback

Wait for active reviews to finish. Keep the previous verified source directory
for rollback. An existing installation is skipped unless `--force` is explicit;
`--dry-run` previews replacement without changing either source or target.

```sh
node /path/to/releases/agent-skills-next/scripts/install-skills.cjs \
  --target /path/to/shared-skills --mode copy --force --dry-run autoreview
node /path/to/releases/agent-skills-next/scripts/install-skills.cjs \
  --target /path/to/shared-skills --mode copy --force autoreview
```

`--force` replaces the entire selected skill entry. A symlink is unlinked without
deleting its source; a copied directory, including local customizations, is
replaced once the new copy or link is ready. Keep authentication, configuration, and review reports outside that
entry. Unselected skills and files outside the selected entry are preserved.
Each skill is replaced separately. If a replacement fails and the installer cannot restore the previous entry, it prints the path where that entry was retained.

Rollback uses the same explicit command with the previous source directory and
the desired `--mode`. Do not restore vendored helper copies into downstream repos.

## Switching to a tool-owned skill

Find the current install source and the directory where your agent discovers the
skill. Keep its verified source revision and any user configuration you will need
for rollback. Check the replacement first in a profile that discovers only the
new copy. Some harnesses also discover skills in a shared home directory.

- **Auto Review.** Follow the [native setup](https://github.com/openclaw/autoreview#install-the-matching-development-skill)
  to export and verify the skill with its matching executable. Keep the Python
  install for repository entrypoints that invoke it and Gateways that need the
  Python library distribution.
- **Beam.** Use the [owner install guide](https://github.com/openclaw/beam/blob/8ee17151e0013cb5de682a78dcf8c7e0795f6ba2/integrations/skill/README.md#install)
  to copy the complete skill and check any hook paths. Preserve the existing
  handoff journal and `BEAM_STATE` during the switch. If the marketplace plugin
  still loads Beam, switch it to a catalog revision without Beam before
  installing the owner copy. The
  [v0.13.0 source archives](https://github.com/openclaw/agent-skills/releases/tag/v0.13.0)
  retain the previous sender for rollback.
- **Crabbox.** Follow the [owner's migration and rollback guide](https://crabbox.sh/integrations/agents.html#migrate-an-existing-crabbox-skill)
  and run `crabbox --version`. Apply the consuming repository's validation rules.
  If the marketplace plugin still loads Crabbox, update it to v0.14.0 or later
  before activating the owner copy. The
  [v0.13.0 source archives](https://github.com/openclaw/agent-skills/releases/tag/v0.13.0)
  retain the previous catalog copy for rollback.

Once the replacement covers your workflow, disable or uninstall the prior entry
through the manager that installed it. For a manual install, move the copy or
remove only the skill symlink, then confirm the active profile finds the intended
skill. To roll back, reverse the switch and restore the previous pinned source.

## Qualification boundaries

The current shared workflow downloads the frozen target commit through GitHub's
tarball and zipball endpoints, then inventories and hashes the downloaded files.
Those checks establish archive identity, not installed runtime behavior. Candidate
archive installation checks are separate from publishing a signed release.

The historical v0.5.0 release has no attached release assets; the source-archive,
inventory, and checksum workflow was added afterward. Do not infer that those
assets shipped with v0.5.0 from the current workflow.

Installer tests cover copy/symlink replacement, rollback, outside-state retention,
and the real copied helper's help path from a directory with spaces and Unicode.
Symlink tests skip when Windows lacks permission to create links. This does not
qualify native Windows provider execution or model access.

The separate installed-source CI jobs check exact candidate tar/ZIP bytes against
Git, then copy-install Autoreview outside the checkout. Ubuntu exercises
Python 3.11 and Windows exercises the real copied PowerShell launcher. Each job
parses fixture operator TOML with the standard library before and after installing
pinned Pillow. The image check verifies a clear refusal without Pillow and
decodes a fixture PNG with it installed.
Help, exact helper-byte `--version` identity, and a genuine unknown-option refusal
run from a directory with spaces and Unicode; source, installation, and external state must remain unchanged.
Windows profile and application-data directories are separate writable test
paths; PowerShell may populate its own module cache there.

These are no-model installation checks, not published-release certificates,
live auth/scanner/sandbox tests, or coverage of every architecture. ZIP executable
mode portability remains unqualified; Windows invokes the PowerShell launcher.

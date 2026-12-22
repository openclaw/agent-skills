# Capture memory

Autoreview stores source text, evidence and Git patches in a private temporary
file outside the reviewed repository. It checks file identity before and after
reading, validates UTF-8 across block boundaries and retains the exact bytes,
including line endings. The helper keeps Git paths, modes, stages, source
identities and evidence roles separate. It verifies the live inputs again
before review and publication.

Partitioning uses byte ranges in the frozen text. Each planned pass references
its change, framing and evidence. The helper checks the size of every pass
and any native transport limits before starting the first pass. It renders
one complete prompt at a time. All passes must complete for a clean result.
A required context that cannot fit still blocks review.

Temporary storage grows with input, formatted copies and pass framing.
Revalidation releases its scratch space after each check. Closing the review
also closes the private files on preparation errors, failed reviews, timeouts
and cancellation. Leave enough free space in the external temporary directory.
A storage failure stops review. There is no per-file limit for ordinary text.

Memory still depends on the selected prompt budget, path and pass counts,
allocation metadata and reviewer results. Images and gzip projections have
their own limits. Git and reviewer processes have separate memory costs.

## Measurement

Run the synthetic benchmark on Linux or macOS. Use a disposable runner with
an explicit memory limit for the larger profiles.

```sh
python skills/autoreview/scripts/measure_capture.py
python skills/autoreview/scripts/measure_capture.py --sizes-mib 16 32 64
```

Each size is the MiB per side of a committed replacement, with a small dataset.
The second command exercises 32, 64 and 128 MiB of source. The 64 MiB per-side
safety limit applies only to this measurement tool. The target in #217 is at
most 64 MiB of peak traced Python allocation for the 128 MiB profile with the
default 512,000-byte prompt budget.

Each size runs in a fresh process. Tracing covers source snapshots, Git and
evidence capture, planning, sequential prompt rendering and final revalidation.
The prompt digest covers each UTF-8 payload in order, prefixed by its eight-byte
big-endian length. Compare runs with the same Git and Python versions. Peak
process RSS includes imports and fixture setup. Child RSS is the operating
system's high-water measurement for completed children, including fixture Git
commands. Neither measures a provider. Test native delivery and failure cleanup
separately.

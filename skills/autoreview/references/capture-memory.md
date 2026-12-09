# Capture memory contract

Issue #217 owns the full capture-to-delivery streaming redesign. This document
sets its first measurable acceptance contract; current capture still retains
complete byte buffers, decoded strings, bundles and prompt lists. It does not
claim that the redesign is implemented.

## Measurement

Run the developer-only synthetic measurement on a disposable Linux runner:

```sh
python skills/autoreview/scripts/measure_capture.py
```

Each 1, 4 and 8 MiB source side runs in a fresh process. The script measures real
source snapshots, committed diff capture, evidence capture, partitioning, retained
prompts and final source/evidence revalidation. It emits helper identity, input,
bundle and prompt bytes, pass count, elapsed time, peak traced Python allocation
and peak process RSS. Fixture creation precedes tracing; process RSS still includes
the interpreter, helper import and fixture creation. No reviewer, provider or
credential probe runs. The measurement's 16 MiB per-side safety limit applies only
to this synthetic developer tool, not to review input admission.

Record the baseline and candidate on the same runner and Python version. RSS is
platform-dependent; traced allocations make the dominant retained-input growth
visible. Do not treat this preparation measurement as proof of reviewer delivery,
subprocess memory, failure cleanup or cancellation.

## Redesign acceptance

The initial target is at most 64 MiB of peak traced Python allocation while
preparing 128 MiB of total synthetic source/evidence with the default 512,000-byte
prompt budget. Measure 32, 64 and 128 MiB profiles in an isolated runner with an
explicit memory limit after the bounded implementation exists. This is a controlled
acceptance target, not a promise about arbitrary Unicode, single-line inputs,
subprocess RSS or provider requests. Keep the small baseline tool bounded until
the implementation qualifies the larger profiles.

Use private, exclusively owned temporary spools for frozen source and prepared
passes. Capture and hash bytes incrementally, retain original Git/path/mode/stage
identities, and revalidate the same source and topology before sending. A spool
must never make an unsafe path, malformed text or unsupported binary admissible.
No file-count or review-input size cap, truncation, partial-review success, new
runtime option or external secret scanner is introduced. Intentional scanner-free
operation remains the policy in SKILL.md.

Prove complete delivery one pass at a time without retaining every rendered pass.
Preserve intact required contracts and existing transport admission. Disk usage
may scale with complete captured input, but spool ownership and cleanup must be
tested on success, preparation failure, source mutation, reviewer failure, retry,
timeout and cancellation. Every requested pass must complete before an aggregate
can be clean. Finally, measure actual process RSS, child-process memory and native
delivery separately; the preparation benchmark alone does not establish them.

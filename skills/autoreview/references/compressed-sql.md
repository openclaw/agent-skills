# Compressed SQL and JSON

Only binary-classified branch additions or modifications at case-sensitive
`.sql.gz` and `.json.gz` paths receive decoding. Plain text and symlink paths keep their existing
review behavior. Every present side must be a regular committed blob. Working files,
Git textconv and external filters cannot supply the decoded contents. Sensitive
paths, including credential-named archives and token stores, are checked before decoding.
A `.json.gz` path follows the same sensitive-path policy as its `.json` name. Binary deletions keep their existing metadata
review. Local and commit mode do not gain compressed-file support.

Each side must contain exactly one complete gzip member with a valid checksum.
Truncation, concatenated members, trailing bytes, invalid UTF-8 and decoded NUL
bytes fail preparation. The helper never executes SQL, writes into the reviewed
repository, or extracts archive filenames. It creates transient decoded files in a private
temporary directory outside the reviewed repository and removes them after diff
preparation. Gzip header names and comments are not
interpreted or displayed. Exact encoded hashes bind those bytes as provenance.

Projection limits apply after the existing Git change classification, before
the projection reads a compressed blob, and while decoding:

- 20 MiB encoded per side and 100 MiB encoded across all decoded sides.
- 32 MiB decoded per side and 100 MiB decoded across all decoded sides.
- 250,000 decoded lines per side and 500,000 across all decoded sides, checked before Git diff allocation.
- 30 seconds per decoded text diff. A timeout fails preparation.
- SQL and JSON files count toward the same aggregate limits.
- A shared 60-second projection budget, checked between blobs and used as the remaining diff timeout, prevents per-file diff deadlines multiplying without bound.

These limits do not bound the existing whole-input Git capture pipeline. Its
streaming and memory contract remains tracked separately in #217.

The textual projection uses the original `.sql.gz` or `.json.gz` path. Finding lines
refer to its decoded text, with line 1 for a compression-only finding. Use null
`source_attribution` for every finding on projected text. Single-line JSON is not
reformatted, so every finding in it uses line 1. Blob IDs bind evidence;
they are not mixed-source attribution records. Every projection records both sides' full Git object IDs, modes, encoded and decoded byte counts,
and SHA-256 hashes. Encoded bytes are rehashed against the committed Git blob ID before decoding. That provenance repeats in continuation context when a diff
is partitioned. Recompression with identical decoded text still produces review
input. It is never silently classified as clean.

Git patch capture remains strict UTF-8. Attributes that force gzip bytes into a
text patch may therefore fail preparation even when decoding would succeed.
They cannot bypass decoding or binary refusal. Explicit `--review-batches`
continues to require its existing text-only range and refuses these projections.
Optional Git-generated hunk labels are removed before decoding the patch; they
are not decoded source and may be byte-truncated by the installed Git version.

This checks gzip structure and text reviewability, not SQL or JSON syntax, generator
reproducibility, database equivalence, or the safety of applying the SQL. Supply
needed generator and manifest context through the normal context flags. Reviewers
still assess the complete supplied assignment and report incomplete assessments.

# Image review

- Codex branch mode supports single-frame PNG, JPEG and WebP images.
- An addition attaches the HEAD image. A modification attaches both the
  merge-base image and the HEAD image, in that order, even if the working
  copy differs. Check both versions for sensitive content before review.
- Deletions use Git metadata only by default, without Pillow. To inspect
  deleted images, use `--mode branch --base <ref> --review-deleted-images`.
  This sends the former pixels from the merge base to Codex. Other binary
  deletions remain metadata only.
- Install Pillow in helper's Python environment (`python -m pip install Pillow`).
  Use vision-capable Codex model + CLI supporting `codex exec --image`.
- No new bypass flag required. Full decoding rejects corrupt/animated files.
- Images: ≤16,777,216 pixels; no dimension >16,384 pixels.
  Decoder bomb warnings fail closed before pixel loading.
- Each attached version counts toward the 20 MiB per-image and 100 MiB total
  encoded limits. The helper checks Git object sizes before capture.
  Exceeding either limit stops the entire review.

- Capture exact bytes from pinned commits and stage only those images in isolated
  workspace; attach through Codex native image input.
- Every pass: path, change, side, media type, byte count, SHA-256 manifest + image attachments
  + text diff. Image findings: original path, line 1.
- Text-only review: no Pillow required.

- Other binary additions and modifications, local/commit image additions/modifications,
  image review with other engines: unsupported; fail closed.
- Missing Pillow or provider image limits: fail review; never silently drop assets.
- Sensitive-path, source-mutation, authentication, sandbox controls stay enabled.

- Partial clones: materialize required Git objects **before** review.
- Isolated Git reader intentionally disables lazy network fetching; never weaken boundary.

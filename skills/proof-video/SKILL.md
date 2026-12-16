---
name: proof-video
description: Annotate measured screenshots and render captioned PR videos from web or native captures.
---

# Visual proof for pull requests

Start with the target project's capture and publication rules. Capture the real
surface before and after the change. Match scale, viewport, data, theme and state.
Include changed error, empty and loading states. A still can show a state.
Record a transition when timing or motion matters.

Follow the project's artifact rules. Keep originals and measurements private
and annotate copies. For [OpenClaw PRs](https://github.com/openclaw/openclaw/blob/main/.agents/skills/openclaw-pr-maintainer/references/media.md#pr-visual-proof),
keep media out of source control and separate from release assets.
Inspect the whole output for private or unrelated content before attaching it.
Capture permission alone never authorizes publication.

## Choose the tools

Use the target project's capture tools. The examples below use a trusted
[OpenClaw checkout](https://github.com/openclaw/openclaw) with development
dependencies and Playwright Chromium installed. Video also requires system
ffmpeg and ffprobe. Run those commands from the OpenClaw root. Installing
this guide doesn't install a renderer.

Elsewhere, capture a clean PNG and record the viewport, scale and target
rectangles. Apply the [geometry rules](references/annotations.md#geometry)
with the project's image editor. For motion, log each action's raw time,
caption and bounds. Use the project's video editor to apply those cues.
If the tools are missing, keep the raw evidence and report the missing step.

## Annotate a screenshot

Read [measured annotations](references/annotations.md) for target selection,
geometry and inspection. Stills need no recorder or video encoder. Re-measure
after layout changes and clear marks during movement.

## Render video

Use a silent MP4 with visible captions. Composite marks before zoom and keep
narration fixed in the viewport. Check the whole result for timing and clarity.

Inspect frames at every cue boundary. Compare duration, caption timing and zoom
targets against the original. The following steps use OpenClaw's renderer.

1. Read [rendering and capture limits](references/rendering.md) before recording.
2. Render once using the instructions for the capture type.
   - For a browser, record with the [Control UI example](references/recording.md)
     and [render the recording](references/rendering.md#render).
   - For native video, [prepare and render the cue sidecar](references/native-captures.md)
     with `--rasterize`. That command produces the final MP4.
3. Inspect the finished file against the [capture limits](references/rendering.md#verified-capture-mode-and-limitations).

# OpenKatana Studio

Studio is the local workspace for human direction, agent-authored edits and final
review. It opens in a browser, requires no OpenKatana account and uses no embedded
AI service. A separate agent with local file and terminal access runs the tools.

## Start together

Follow [setup](SETUP.md), then run `openkatana studio projects/my-first-film`.
Open the printed loopback URL.

**Start → Set up your agent** provides one portable GitHub/CLI setup prompt.
It runs `python scripts/setup.py`, installs the included skill into the project,
and asks the agent to check dependencies before editing. The same instructions
work with any agent that has terminal and file access. CLI is the default;
MCP remains optional. No platform-specific account connector is provided.

Copying a prompt does not establish a connection or launch an agent. The agent
confirms its own readiness. Setup does not authorize paid jobs, model downloads,
uploads or publishing.

## Four focused views

- **Start:** the setup entry point, three-step workflow and eight capability groups.
- **Studio:** three numbered steps: **Brief & media**, **Preview & refine**,
  and **Render & review**. Describe the film beside its preview, attach media,
  then copy the brief to your agent. Select a shot or expand **Adjust the edit**
  for shot controls, soundtrack and image workflows. **Build a first cut**
  and **Timeline source** are optional disclosures. The step buttons jump to
  each section; render controls sit in the final step.
- **Tools:** a searchable, categorized inventory of the actual CLI/MCP catalog.
  Each large tool card opens its Markdown guide with a click or Enter/Space.
  The separate parameter disclosure and Add to brief action remain independent.
  **Add to brief** requests agent use of a tool; it does not execute that tool.
- **Review:** recorded render jobs, video playback/download and human verdicts.

Advanced 3D, HDR, model processing and custom composition tools are discoverable
in the library and invoked by the agent/CLI. A library entry does not imply that
every dependency/model is installed or that it has a dedicated graphical editor.

## Working in the same project

The brief includes the current workspace, project ID, revision and imported media
inventory. Copy it to the agent, or download it as Markdown. Brief drafts are
stored in this browser, per project. Nothing is automatically sent to an AI.

Studio checks saved project state every four seconds while the page is visible.
External changes load automatically when there is no unsaved edit and preview
playback is idle. If the human has unsaved changes, Studio shows a conflict notice
and preserves the original revision. A stale save is rejected by the server.
Loading the saved version requires confirming the discard of unsaved timeline
changes. The written brief is retained. A hidden tab resumes checks when visible.

Studio edits the timeline as it is written. The preview plays the canonical form,
but the shot controls change only the fields you touch, the soundtrack control
changes only the first track, and native forms (`t0`/`t1`, beats, `$palette`,
`looks`, notes) are saved unchanged. Text typed in **Timeline source** counts as
an unsaved edit: background checks never replace it, and Save and Render wait until
it is validated and saved or the project is reloaded.

Render does not wait for strict review mode: you judge an edit by its result, so
Studio starts the render even when review checks are open. The job records them
(`review_checks_open`), Studio says how many were open, and the job list marks
that render. An agent's `start_render` still refuses until they are done. A saved
reference plan the timeline does not follow stops a Studio render too, with the
differences listed.

**Review checks** (under Render & review) shows strict review mode's open checks.
Studio runs two of them with
the tools an agent uses, so they are recorded the same way, and shows the frames
it made:

- **Look at the source** makes six frames spread across a timeline clip's source
  (one for a still) with `preview_source`.
- **Preview the saved version** renders six frames spread across the saved
  timeline with `preview_timeline`. Save first: it previews the saved version,
  and a later save needs a new preview.

Matte reviews, identity checks and motion measurements are listed with the agent
tool that does them (`review_mask`, `inspect_identity`, `revise_motion`). Studio
cannot turn strict review mode off or mark a check done; an agent sets the mode
with `set_review_policy`.

## Editing aids

- **Effect inspector** (Shot controls → Effects) lists the selected shot's local effects (`local_*` entries in its
  `fx`). Each field gets a control built from the validators' own tables: number boxes with their ranges, choices,
  switches, colours and [x, y] pairs. Add an effect, add or remove a field, or edit a field as JSON with `{}`.
  - **As written.** A value the control cannot show exactly is shown as JSON and left as written until you edit it:
    an audio binding, a cubic-bezier ease, a colour written another way, point keyframes, regions and curves.
  - **One change at a time.** Every change is one unsaved edit that Undo reverts, and an edit the timeline contract
    refuses is undone with the reason shown.
  - **New values.** A newly added field starts at a valid placeholder (0, 1 or the range's low end, the frame centre,
    the first choice), not at the renderer's own default.
  - **Keyframes.** ◆ opens the curve editor for a number field. Key at playhead adds a key with the value the curve
    has there. Drag a key to change its time and value, double-click to add one, and Delete removes the selected key.
    The ease menu sets how the selected key eases into the next one.
    - Times are seconds from the shot start minus the effect's `at`, written on the frame grid.
    - Keys stay in time order, the last one stays in the shot, and there are at most 64.
    - Removing the last key leaves its value as a plain number.
  - **Not covered.** Timeline `post` entries, shot `layers`, look effects, the built-in camera effects and shader
    plugins (`local_shader`) are still edited in the timeline JSON box.
- **Timeline lanes** (under the sequence) show the shots, timeline titles and sticker events on a time ruler, with
  the playhead. Each edit is written into the timeline as authored (frames stay frames, seconds stay seconds) as one
  unsaved change that Undo reverts. An edit the timeline contract refuses is undone, with the reason shown.
  - **Roll a cut.** Drag the cut between two shots. The first shot ends later or earlier, and the second starts later
    or earlier in its clip by the same time, so the timeline keeps its length and nothing after the cut moves.
  - **Trim or move a title or sticker event.** Drag its edges to trim it, or its middle to move it.
  - **Split a shot.** Press C, or Split at playhead, to cut the shot under the playhead in two. Both parts keep the
    shot's camera and effects, so animated ones now run over each part. The incoming transition stays on the first
    part and the outgoing effect moves to the second.
  - **Snapping.** Edges snap to the playhead, the start, the end and every other edge within 6 px. Hold Alt to place
    them freely.
  - **What is edited in the JSON box instead.** Shots that ramp their speed, splitting shots with layers, and items
    written in a form Studio cannot match. The timeline's own length is not changed here (there is no ripple edit).
  - **Hosted Studio** hides the lanes.
- **Undo and redo** (buttons beside Save, or Ctrl+Z and Ctrl+Shift+Z / Ctrl+Y outside text fields) step through
  the changes made since the project was last loaded or saved, up to 100. Loading from disk (a save, a reload,
  or an agent's save) starts a new history.
- **Saved versions** (in Render & review) lists the timelines earlier saves replaced (`history/<revision>.json`,
  newest 50). Load makes one the current unsaved edit; Save brings it back, with the usual revision check, and
  Undo returns to what was there before. Hosted Studio hides this list.
- **Safe-zone guides** (beside the playhead) shade the areas TikTok, Reels or Shorts usually cover with their
  buttons and captions, or draw 90% title-safe and 93% action-safe frames. The platform zones are approximations,
  not published specifications. Guides are drawn over the preview only and never appear in a render.
- **Moving titles:** drag a timeline title (a `text[]` item with `pos`) on the preview to move it; Shift + wheel
  over it changes its size. The new `pos` or `size` is written into the timeline as authored, as an unsaved edit.
  Titles anchored to a face or an object track, or written in a form Studio cannot match to the saved timeline, are
  edited in the JSON box.
- **Diagnostic overlays** (beside the safe-zone guides) show what the engine uses, through the shot's camera:
  - **Tracks:** each object track's box from the clip's `tracks`, named, and dashed amber where the tracker lost it,
    plus the face track's eyes and eye-distance circle.
  - **Matte:** the clip's matte, tinted.
  - **Tracks and matte:** both.

  Like the guides, they are drawn over the preview only.
- **Sticker handles:** drag a sticker on the preview to move it, Shift + wheel to scale it, Ctrl + wheel to turn it
  by 5 degrees.
  - **The first edit freezes the event.** It writes the whole event as drawn (`slots`, `ids`, `sizes`, `angles`), so
    the other stickers stay exactly where they were.
  - **Pinned events.** A sticker pinned to an object track moves in box units from its track point. An event that
    sizes its stickers with `size_box` is scaled in the JSON box.

  Overlays and handles need the in-page preview, so a hosted Studio hides them.
- **Scopes:** open Scopes under the transport for a waveform, RGB parade, vectorscope or histogram of the previewed
  frame, redrawn with every frame, with the share of clipped and crushed pixels. It samples up to about 250,000
  pixels of the preview; the `video_scopes` tool reads every pixel of a still or a video frame and reports the
  numbers (levels, clipping, broadcast range, saturation, colour cast).
- **Frame comments:** Alt + click the preview to pin a comment to the current frame and point. Comments are
  saved at once in `comments.json` (they are not part of the timeline), listed under the sequence with Go and
  Resolve, and drawn as numbered pins on their frame. An agent lists, adds and resolves them with the
  `frame_comments` tool; its comments and answers are marked as the agent's. Nothing is deleted.
- **Edit by transcript** (under the sequence): choose a video and a transcript that `transcribe_audio` wrote, load
  it, and edit the lines (delete words, drop or move lines). Tick fillers or set a longest pause, then build the
  cut. It arrives as an unsaved edit, with one shot per piece and the matching sound, so Undo reverts it and Save
  keeps it. Only recorded words can be used. This is the `transcript_edit` tool; see
  [EDITOR_TOOLS.md](EDITOR_TOOLS.md#editing-dialogue-by-its-transcript). Hosted Studio hides it.
- **Proxies** (beside the safe-zone guides): the preview draws large clips (over 675 px on the long side) from
  540-pixel JPEG copies kept in `.openkatana/proxies/`. Ticking it makes them for the clips in the edit. A changed
  frame gets a new copy. Clips with a matte keep their full frames, and renders always read the full frames.
- **Live updates:** Studio listens to `/api/events` (server-sent events) and reloads the project, render jobs or
  comments as soon as their files change, instead of every 3-4 seconds. LIVE beside PREVIEW shows the
  connection; if it drops, polling resumes.

**Render settings** (in Render & review) choose the workers, PNG files or
streaming, CPU or GPU drawing and the encoder for the next render; Default leaves
a setting to this computer's `OPENKATANA_RENDER_*` variables. The choices are
remembered in this browser. Encoders that were never tested are marked
"(untested)"; see [RENDERING.md](RENDERING.md). Review shows the settings each
job used and, while it runs, how many frames it has drawn. A hosted Studio hides
these settings, because the hosted server renders with fixed ones.

Large clips over 64 MB should be imported by the agent/CLI; the browser upload
path is intentionally limited. Preview frames are silent; review audio in the
rendered MP4. Imported clips use their first frame for the basic Images panel;
whole-clip processing is available in the tool library.

## Reading guides

The guide body scrolls independently. Copy, Download .md and Close remain in
the fixed header on desktop and narrow layouts. Copy and Download include the
complete guide, regardless of scroll position. Downloads have portable filenames.

The Start page links to the GitHub repository and has no project resume bar or
permanent status footer. Action feedback appears in a dismissible notification;
errors remain visible until dismissed or replaced by the next action.

## Interface and distribution

Studio uses local HTML, CSS, JavaScript and OpenKatana branding, included in the
wheel/source bundle. It is a loopback-only, single-user application. Nothing is
automatically sent to an AI service.

Local MCP setup is available from Agent setup. It does not require a hosted app.
See [hosting options](HOSTING.md) for the separate requirements of remote access.

## Verification

`python scripts/test_studio_live.py --out work/studio-check-NEW` exercises an
isolated project: onboarding, full tool discovery, guide reading, import,
planning, editing, revision conflicts, agent refresh, native syntax surviving a
Studio save, the soundtrack control, a protected JSON draft, strict review mode and its review checks,
render settings reaching the job, a real local render and 390px responsive layouts. It also checks cross-origin write/invalid-host rejection
and bundled asset serving. This test uses existing Chrome/FFmpeg, no models or
provider jobs. Screenshots and a JSON result are written under the chosen folder.

# Editor tools and reference matching

OpenKatana has 83 shared MCP/CLI operations; [TOOLS.md](TOOLS.md) lists all of
them by area. Use the CLI catalog for exact signatures and check runtime
readiness before invoking optional workflows.

| Editor need | Available surface | Important limit |
|---|---|---|
| Inspect footage | inspect_media, preview_source, source_contact_sheet | Up to 96 timestamped frames per sheet request; inspect adjacent frames for boundaries |
| Find reference events | analyze_reference | Scene-change and audio-energy candidates; flashes can look like cuts; no OCR/transcription or semantic beat detection |
| Measure a reference frame by frame | analyze_reference `measure` | Cuts and dips, picture cadence, look per shot, texture speck rate, and the median cut transition as `local_curve` arrays (see Measuring a reference); estimates to verify on the frames |
| Measure reference energy | analyze_energy | Cuts, white/black flashes, shake bursts, pans, motion hits with ready timeline entries, per-second rates, 0.5 s curve, chart; `reference` adds a per-second check of a render; fast camera moves can still read as cuts, inspect frames |
| Plan cuts to music | plan_music_edit | Beat-aligned cut list (tempo-aware pace per level section, half-beat burst after a drop), suggested specials/punch/shake, optional draft timeline from imported clips; a starting point, nothing saved |
| Cut to music | analyze_audio | BPM + octave candidates, constant beat grid fitted to onsets, downbeats, onsets, level sections, silence, EBU R128 loudness, timeline image; estimates (constant tempo assumed), confirm by listening |
| Custom motion graphics | render_page | `workers` (1-16) browsers share the frames; each extra one must first match a sample frame, which catches pages that depend on load time. A project HTML/CSS/SVG/Canvas page with `window.openkatanaPage = {width, height, fps, frames, render(t, f)}` rendered to a PNG clip after a forward/reverse determinism check; same-origin sandbox, blocked requests listed |
| Sound effects | list_sfx + timeline `audio.cues` | OpenKatana's own synthesised hits, impacts, whooshes, risers, clicks, slaps, pops, glitches, dings, shutters (4 variants each) at category levels; not recordings |
| Transcribe speech | transcribe_audio | Word timings from faster-whisper (optional extra) with a Whisper model already in the local cache (never downloaded); CPU fallback when the CUDA runtime is missing; machine output, check words, names and timings |
| Captions from word timings | make_captions | With `lyrics`, aligns the song's lyric lines to the heard words (one caption per line). Groups a words JSON (e.g. from transcribe_audio) or SRT/VTT into caption events (clean, bold_pop, karaoke, lower_third, title_card) + SRT/VTT; timings must be checked against the audio |
| Cut dialogue by editing the transcript | transcript_edit (Studio: Edit by transcript) | Matches edited text (deletions, moved passages) or word ranges to a video's words file; cuts fillers and long pauses; returns an unsaved timeline with one shot per piece and the sound cut on the same frames (one WAV, 5 ms fades), plus re-timed words for make_captions. Only recorded words; timings are the transcript's, so check cuts by ear |
| Follow a subject / reframe | track_object, `cam.follow`, auto_reframe | Template-matching tracker (no learned model) writes a track in the face-track format; lost spans are listed, never invented. auto_reframe proposes the timeline at another size with a follow camera on tracked shots, unsaved |
| A look no effect offers | shader plugins (`local_shader`, `shader` transition) | The project's own GLSL with declared params, drawn in WebGL2 (docs/SHADERS.md); one pass, no time limit of its own |
| Choose the actual font | list_fonts, preview_fonts, import_media | 26 bundled SIL OFL fonts (listed first, licence and copyright; import copies the licence into the project) plus metadata/specimens of local font files; no automatic font identification, licensing clearance for other fonts, or downloads |
| Match typography | Supplied fonts, weight/style, size, placement, parts, tracking, scale_x/y, hollow fill, glow, typewriter, flicker | Original graffiti shapes deliberately differ; font choice still requires visual verification |
| Match cuts and retiming | Timeline f0/f1 or t0/t1, src/srcf, speed and ramps, stutter, two-shot transitions; analyze_clip interpolate builds a higher-fps clip; analyze_clip retime builds an exact-frame slow-motion plate | Full supported fields are in TIMELINE.md; no arbitrary unsupported field is accepted. For slow motion prefer retime (one new picture per output frame, used at speed 1): an interpolated clip re-sampled at speed < 1 is blended again and stutters on baked repeats |
| Match effects and cameras | Timeline cam/fx/layers/look/post plus workflows | Parameters must be measured; a similar effect name does not establish parity |
| Avoid slow repeated imports | import_media_batch | One source hash per batch; partial outcomes recorded and never blindly repeated |
| Author/save | get_project, plan_edit, validate_timeline, save_timeline | Recipe is optional; it does not recover a reference edit |
| Recipe families and presets | build_recipe | Original starting timelines for beat_cut_punch, xerox_ink, mono_noir, cutout_collage, speed_ramp_freeze, facelock_strobe, timed_type, glitch_hits from imported clips (music drives beat families), or one of 12 OpenKatana presets (a family plus a look and finishing; get_capabilities presets); validated, not saved |
| Storyboard before footage | plan_storyboard, fill_storyboard | Music-planned slots with briefs (part, role, shot, subject, camera, seconds needed) and slate pictures; filling checks footage length; verdict "GAPS storyboard: k of n slots still to fill" / FILLED, and a storyboard_gaps validation warning while slates remain |
| Motion revision | revise_motion | Renders the saved timeline, measures cuts/flashes/shake/jitter/camera movement/motion energy per second against a reference, then up to 4 bounded camera-only revisions on unlocked shots (best kept, saved only if better); cut/flash shortfalls and measures that do not respond to camera edits are reported for the editor; feeds the optional `require_motion` review gate |
| Matte review | review_mask | Sheets of the source every 0.25 s plus the last frame with the background tinted, the matte edge outlined and coverage per frame (flags empty/full mattes and coverage jumps); records accept/reject; strict mode blocks matte-dependent renders until the current matte is accepted. `analyze_clip masks` mode `refine` grows/shrinks, fills holes, smooths over frames and feathers an existing matte. No point-prompted segmentation model is installed |
| Identity references | bind_reference, inspect_identity | Named references (identity, style, product, location) with asset hashes; a face-crop comparison sheet of an asset against them (visual only, no biometric score) with an accept/reject decision; strict mode refuses generated (Comfy-imported) clips until accepted against every identity reference |
| Enforce a reference specification | save_reference_plan, audit_reference_plan | Checks the authored specification; the agent must first verify that specification against the reference |
| Review frames and playback | preview_timeline, compare_reference, preview_segment | Client/model must support actual video/audio review; creation of previews is not review |
| Try one effect before using it | preview_effect | One shot with only that effect on a project image/video or a built-in test card: an mp4 and a 6-frame contact sheet; at most 960 px wide and 120 frames; any shot fx name the timeline accepts, effect packs included |
| Talk about shots by number | shot_sheet | A numbered sheet, one picture per shot of a render or reference, labelled with the start time; the person reviewing can answer "keep 4, replace 10" |
| Check eyes before choosing a source window | eye_sheet | Crops around both eyes across frames of a clip (bundled YuNet landmarks) to see where the gaze holds the lens and spot face-replacement eye artefacts; visual only, no gaze score |
| Optional strict gates | set_review_policy | With strict on, start_render needs every timeline source inspected (preview_source/source_contact_sheet) and the current revision previewed (preview_timeline); records are not proof of human review |
| Render and review | start_render, get_render, review_render | Agent approval is not user approval; keep MCP connected while rendering |
| Masks/face tracks/flow | analyze_clip | Face tracks use the bundled YuNet model (box, eyes, nose tip, mouth corners) or the OpenCV cascades (eyes); masks are local heuristics; all need visual checks; semantic weights are separate |
| Comfy | build/check/submit/collect/import_workflow_output/process_clip | Explicit local SDK execution; model availability varies. process_clip kind cutout: point-click subject cut-out (clicks on the first frame, SAM2 video model already installed, one job per clip); OpenKatana's nodes link into custom_nodes with scripts/install_comfy_nodes.py |

Advanced scene and composition routes are documented below and in their
dedicated guides. Model-dependent workflows require installed dependencies.

## Editing dialogue by its transcript

1. `transcribe_audio` on the recording writes a words file. Read it, and correct the words against the audio.
2. Call `transcript_edit` with only `words` and `asset` (a video imported whole, so it keeps its sound). It returns the
   transcript as numbered lines.
3. Call it again with `text`, the lines as they should be heard. Delete words, drop lines or move them. A repeated
   phrase is matched to its nearest occurrence after the previous match. `ranges` (`[[first, last], ...]` word
   numbers) does the same by number.
4. Add `remove_fillers` to drop um/uh/erm/hmm (or give your own single-word `fillers`), and `max_gap` to cut pauses
   longer than that many seconds.

Each piece keeps up to `pad` (0.08 s) of the silence on either side, at most half of the pause, so neighbouring words
are never clipped. The pieces become shots on the video's clip, cut on frame boundaries. One WAV in `media/` holds the
same sound slices, with a 5 ms fade at each cut, so picture and sound stay together however the pieces move.

The result is not saved. Preview it, then `save_timeline`. `words_file` holds the kept words re-timed to the cut, for
`make_captions`.

For an excerpt (imported with `start`/`duration`, which keeps only the picture), also import the excerpt `audio_only`
with the same `start` and pass it as `audio`, and pass `offset` = that `start`, since word times count from the
original file.

In Studio, **Edit by transcript** (below the shot strip) does the same. Pick the video and a transcript from
`transcribe_audio`, load it, edit the lines, and build the cut. It arrives as an unsaved edit that Undo reverts.

The tool cuts where the transcript's word times say. Whisper's times can be off by a few hundredths of a second, so
listen to each cut, and widen `pad` if word edges sound clipped.

## Captions that follow sung lyrics

Speech recognition mishears singing. Give `make_captions` the song's `lyrics` (the text, one caption per line) along
with the words file from `transcribe_audio`. The lyrics are then aligned to the heard words, and each line becomes one
caption shown as written.

- **How words are matched.** The two word sequences are aligned the way a spelling diff aligns them:
  - A lyric word matches a heard word that is equal or close in spelling (difflib ratio of at least .7), so "rain"
    takes the timing of a misheard "train".
  - One lyric word may also take two heard words that spell it together ("to night").
  - Ad libs and misrecognised extras are skipped.
- **Unheard words.** A lyric word that was not heard shares the time between its matched neighbours by length. If
  there is no gap, it borrows half of each neighbour.
- **Section labels.** Blank lines and lines wholly in brackets (`[Chorus]`, `(x2)`) are skipped.
- **What the result reports.** `lyrics` gives the share of words matched, each line's times and matched share,
  `check` (lines under half matched), and the count of heard words left unused. It writes `lyrics-words.json`: a words
  file with a `lines` list, which `make_captions` reads again with the same lines.

The timings are those of the recognition. When a line is flagged, or the recogniser heard little of a passage, check
it against the audio. Very long songs (more than 4 million lyric-word × heard-word pairs) are refused; align them a
section at a time.

## Exact text controls

Set `fill:null` for hollow text. Omitted fill remains white. Set `stroke` to a
hex color and `lw` to its width. Use `render_style:"explicit"` on typewriter or
mixed-part text to honor `stroke:null`, `lw:0`, alignment and the actual supplied
weight/style during measurement. Omitted render_style preserves tested legacy
typewriter behavior, including its fixed stroke and centered layout.

`tracking` adds pixels between characters; `scale_x` and `scale_y` independently
scale the text (positive factors). Letter layout is Unicode-codepoint based, not
a general complex-script shaping engine. For contextual scripts, use the new
composition route described in COMPOSITIONS.md; legacy per-letter effects keep
their prior behavior.

`opacity_keys:[[0,1],[0.1,0],[0.2,1]]` uses step changes in seconds relative to the
text event. `letter_opacity_keys` contains one such list per Unicode character,
including spaces, for measured letter flicker. Optional deterministic `flicker`
accepts `hz`, `duty`, `min_alpha`, `seed` and `per_letter`; use explicit keys when
reproducing measured timing. Seeded flicker alone is not reference equivalence.

## Reference plan

First inspect and manually verify a reference's timings and literal text. Save a
plan with `source` (absolute media path), `fps`, `frames` (target excerpt length),
`cut_frames` (all internal cut boundaries), and optional:

- `texts`: objects with exact `text`, `f0`, `f1`, and optional `family` (matched against global text, shot text
  layers and graffiti layers, with layer timing converted from `at`/`d`).
- `fonts`: objects with timeline `family` and exact font-file `sha256`.
- `shots`: objects with zero-based `index` and `fields` containing a recursive
  subset of that shot's required camera/effect/layer settings.
- `allow_extra_text`: defaults true for additional titles; false rejects extras.
- `notes`: explain measured requirements and any user-approved adaptations.

All frames are on the target timeline's fps, and f1 is exclusive. Do not pretend
that an automatically found scene boundary or guessed lyric is verified. Plans
keep their source hash and previous versions. The audit reports precise mismatches;
the agent render operation blocks mismatches. Changing the plan to hide a failed
comparison is not a fix. It needs an explicit, documented change to the brief.

`compare_reference` pairs images at supplied times; `render_offset` is added only
to the render times. `side_by_side` also writes a video with the reference on the
left and the render on the right, at the same height, with the reference's audio;
`look` returns tone, saturation and colour-cast medians of both files and their
difference (render minus reference), the numbers to aim an adjustment layer at.
`preview_segment` returns a playable MP4 and, when audio is
present, a WAV/audio content block. If the client cannot play or hear them, report
motion/listening review as unverified.

## Measuring a reference

`analyze_reference` with `measure` reads every frame of the window on a 60-fps clock (up to 120 s), the rate every
reference is analysed at: a slower source repeats its frames (24p in a 2-3 pattern), so frame numbers and curves line up
with a 60-fps timeline. The report gives `fps` (60) and the `source_fps`.
Every answer is an estimate for the editor to check on the frames.

| Measure | Returns | How |
|---|---|---|
| `cuts` | `{frame, time, kind}` per event; the report adds `structure`, `colour` and `luma_ratio` | A cut changes both the picture's structure (brightness-normalised thumbnails) and its colour distribution; flicker, whips, spins and blur bursts inside a shot change only the structure and are not reported. A brightness step with little structural change, or a change whose picture comes back within a few frames, is a `dip`. A dip that also changes the picture (an exposure drop during a camera move) can still read as a cut: `luma_ratio` shows the step |
| `cadence` | `pictures_per_second`, `base_fps`, `gap_counts`, `pattern` | A frame changing clearly more than both neighbours is a new picture; the rate is the frame rate over the mean gap. 24p material on a 60p clock reads 24 with gaps of 2 and 3 about equally often, even when effects move on every frame |
| `look` | overall and per-shot luma percentiles, saturation, shadow and highlight cast | Medians over the frames; per shot between the measured cuts |
| `textures` | `overlap_by_lag`, `speck_pictures_per_second` | Small bright specks (dust, scratches); the share still there one to six frames later. Specks of a 24p overlay on a 60p clock overlap about 0.6 at one frame. Bright points in the footage persist too and pull the rate down |
| `transitions` | `local_curve` arrays: `scale`, `dx`, `dy`, `blur`, `exposure` | For the real cuts followed by 12+ frames: the frame-to-frame affine move (ECC), the defocus radius (gradient spectrum against the shot's settled frame blurred by known radii) and the brightness against the settled frame, each the median across cuts so every shot's own camera move averages out. The arrays drop straight into a `local_curve` effect; `exposure` carries all the brightening, so lower it and raise `glow` to move part into a bloom |

Measured on a 60-fps, 37.6 s music-video reference whose 39 cuts and two exposure dips were verified by hand
(the one these tools were developed on): all 39 cuts found with no false cuts, one dip found two frames late and one reported as a cut;
cadence 23.98 (gaps 2 and 3); the transition read 0.93 scale and 0.05 of the height high at the cut, a 0.037-height
defocus clearing by frame 9 and 1.9x brightness easing to rest by frame 28, matching the hand measurement.

## Matching one shot's colour to another

`match_color` proposes a grade that brings a source shot to a reference shot's levels and colour balance. Give it a
video or still for each, and up to six frame times each (default the first frame). It reads every channel at fixed
percentiles and fits two grades:

- `local_lift_gamma_gain`: lift, gamma and gain per channel, then a saturation that matches the mean chroma. It is
  fitted against the reference with that saturation undone, for four rounds, because saturation mixes the channels.
- `local_curves`: per-channel curves through the matched 0.5th..99.5th percentiles. They are closer, but flat
  outside the measured range.

`fit` gives, for the picture before and with each grade, the mean difference of the matched percentiles per channel
(8-bit levels) and the mean chroma next to the reference's. `preview_image` shows source, both grades and reference
side by side.

- **What the preview draws.** The fit and the preview use a Python copy of the Colour pack's formulas, rounded the
  same way. The tests render both grades in the engine and compare them with the copy: at most one level apart, on
  under 1% of pixels.
- **What it matches.** It matches whole-frame statistics, not objects. Two shots with different content (a red wall
  in one, sky in the other) end up with the same distribution, which may not be the look wanted, so check skin and key
  objects with `video_scopes`.
- **Tested accuracy.** On a test picture graded with a known lift/gamma/gain and 0.8 saturation, the proposal brought
  the error from 31, 11 and 3 levels to at most 2 (lift/gamma/gain) and under 1 (curves). Matching a picture to
  itself returns the identity grade.

## Previewing one effect

`preview_effect` renders a shot with only the named effect, through the same validator and engine as a saved
timeline, so a value that would fail there fails here first with the same message. It writes to the project's
`.openkatana/effect-previews/<id>/`: `render/video.mp4`, `contact-sheet.png` (6 frames, labelled with frame and
time), the `timeline.json` it rendered (a record: its generated source frames and copied fonts are deleted after
encoding, so it is not meant to be rendered again) and the render receipt.

```json
{"project_id": "demo", "effect": "local_turbulent_displace",
 "params": {"amount": [[0, 0], [1, 60]], "size": 120}, "seconds": 2, "fps": 30}
```

- `effect`: any shot `fx` name from [TIMELINE.md](TIMELINE.md) (camera moves, post effects, `local_*` effects and
  the effect packs); an unknown name is rejected with close matches. `params`: the effect's fields; omit for
  defaults; a `clip` field can name `source`.
- Fonts: effects that draw text (`big`, `word`, `type`, `tag`, `local_scramble_text`, `burst` with `letters`) use
  the `family` in `params`: a font the project's `timeline.json` declares under that family, else a bundled OFL font
  of that name (Inter, Anton, Bebas Neue, ...). Without a `family` the preview uses the bundled Inter (warning
  `font_default`); `params` in the result shows the family used.
- `source`: a project-relative image or video. Without it the preview uses a built-in moving test card (grid,
  colour shapes, text, a gradient, an overexposed light spot, a ball bouncing across the frame and a frame
  counter), so effects that use earlier or later frames (`trail`, `stutter`, the Time pack) have motion to act on.
  A still picture holds for the whole preview; a time effect on one gives warning `still_source`. `at` starts a
  video source later; a short video ends the preview early (warning `source_short`).
- Matte effects (`cutout`, `outline`, `contour`) need a clip with a subject mask, which a preview source does not
  have: they render the source unchanged with warning `needs_matte`; try them in the project timeline on a masked
  clip.
- Size: `max_width` (64..960, default 960) limits both sides; `seconds` x `fps` is at most 120 frames. Rendered
  and generated frames are deleted after encoding; for a video source the excerpt mp4 is kept.

## Batch import

Use `import_media_batch` with a stable request_id and 1..32 excerpt objects:
`{"start":3.5,"duration":1.2,"max_width":1920}`. `audio_only:true` extracts audio.
Repeated IDs return the recorded receipt, including partial/failed outcomes;
inspect recorded assets rather than re-importing them. Source stat changes during
the batch fail it. A full content hash is calculated once, not cached indefinitely.


## 2026-10-20: independent 3D expansion

Actual 3D scene rendering is now available. Read [the scene guide](SCENE3D.md)
(from the repository root: docs/SCENE3D.md) or `read_guide(topic="scene3d")`.
The added operations are `create_scene3d`, `inspect_model3d`, `import_model3d`,
`check_scene3d`, `render_scene3d` and `render_blender`. They use bundled MIT
Three.js/cannon-es or separately installed Blender. See CAPABILITY-GAPS.md
for runtime limits and unverified combinations.

## Composition and plugin expansion

`create_composition`, `save_composition`, `inspect_composition`,
`render_composition`, `list_plugins` and `run_plugin_operator` add original
responsive layout, contextual shaping, reusable components/effects and validated
editing-operation proposals. They export clips into the existing timeline. This
replaces the missing functional route, while private native syntax/ABI, glyph
binary plugin compatibility remains unsupported. See COMPOSITIONS.md.
For glyph outlines use `shape_text`; see RELEASE-TOOLS.md.

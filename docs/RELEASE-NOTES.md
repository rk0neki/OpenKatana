# OpenKatana 0.2.0

Faster renders when you ask for them, editing in Studio, compositing, colour, audio and tracking, and projects that no
longer lose work when several programs use them. 83 shared tools (eight new), 96 Comfy nodes and seven saved Apps.
Defaults are unchanged: a timeline that uses none of the new fields renders pixel for pixel as before (checked on the
240-frame bench timeline).

## Rendering

- `workers` (1-32 or `auto`) draws frames in several browsers at once and delivers them in order; frames, frame trace
  and video are byte-identical for any worker count. On a 240-frame 1080x1920, 60 fps timeline (Windows 11, 16
  threads, RTX 3060 Laptop GPU) the default render ran at 3.7 fps and `workers=6` with `stream` at 9.2 fps.
  `render_page` and `render_composition` take `workers` too.
- `stream` pipes frames straight into FFmpeg: the bench render used 3.5 MB of disk instead of 716 MB, with the same
  video bytes.
- `encoder`: libx264 (default), `auto`, NVENC (H.264, HEVC, AV1), Quick Sync, AMF, VideoToolbox and SVT-AV1. Every
  render runs a test encode first; if it fails, the render uses libx264 and the receipt says why. AV1 NVENC, AV1
  Quick Sync, AMF and VideoToolbox were not tested on hardware.
- `gpu`: opt-in GPU rasterization. It gives no speed-up for the per-pixel effects; the receipt records the renderer.
- A render queue with priorities and a memory budget, ProRes and DNxHR delivery masters, `render_batch`, and render QA
  that also checks localised and red flashes, text contrast and overlap, A/V sync and clipping.
- Studio's render settings panel and the `OPENKATANA_RENDER_*` and `OPENKATANA_ENCODER` variables set the same
  options. [Rendering](RENDERING.md) has the measurements.

## Studio

- Live updates when an agent or another program changes the project, and saved versions with undo and redo.
- Timeline lanes (roll, trim, move, razor, snapping), title drag, sticker handles, safe zones, scopes, track and matte
  overlays, preview proxies, and an effect inspector with a keyframe curve editor.
- Frame-pinned comments your agent reads and answers (`frame_comments`), and editing by transcript (`transcript_edit`).
- Studio edits the timeline as written: native syntax, beats, palettes, looks and notes are kept. It refuses to save
  or render while the JSON box holds text that was not applied.
- A Review checks panel lists strict review mode's open checks and runs the source and preview checks. Studio's Render
  does not wait for them: the job records which checks were open. Agents' renders still wait.

## Compositing, colour, audio and tracking

- Overlay transforms, feathered Bezier masks, track mattes, masked adjustment layers, nested timelines (comps) and
  keyframed cameras ([Timeline](TIMELINE.md)).
- A colour pack: `local_lut` (`.cube` LUTs), `local_curves` (RGB curves) and `local_lift_gamma_gain`, plus
  `match_color` and `video_scopes`.
- Per-track audio processing: keyframed volume and pan, EQ (up to 8 bands), high-pass and low-pass filters, a
  compressor, denoise, a de-esser, echo and reverb sends, stems and audio-reactive values. Audio is read a second at
  a time: one minute of three ducked tracks peaked at 3.8 MB of memory instead of 252.8 MB, with identical output.
- `track_object`, a follow camera, `auto_reframe`, and text and stickers pinned to tracked objects.
- [Templates](TEMPLATES.md) (`.oktemplate` packages, `check_template`, `render_batch`), [GLSL shader plugins](SHADERS.md)
  and captions aligned to supplied lyrics.

## Reliability

- Studio, the CLI, MCP and render jobs no longer lose each other's saves. Project, review, identity, plan, storyboard
  and batch-import records are written under an operating-system lock that is released if a program crashes, and a
  crash mid-save no longer blocks later saves.
- Render jobs: two starts of one request no longer race, a reused request ID with different options is refused, and a
  worker that died while queued shows as interrupted.
- A failed render always stops FFmpeg (with its child processes on Windows) and leaves no partial video. Render QA
  reads the video a frame at a time instead of holding it in memory.
- `validate_timeline` writes nothing to the project. Comps and preview proxies are built once, beside the files a
  reader may still be using.
- The hosted worker image pins Playwright 1.64.1, whose driver works inside the gVisor sandbox.

## Tools

Eight new tools, 83 in all, each also a ComfyUI node: `frame_comments`, `video_scopes`, `check_template`,
`render_batch`, `track_object`, `auto_reframe`, `transcript_edit` and `match_color`.

## Behaviour changes

- A reused `request_id` with different render options is an error instead of returning the earlier job.
- Studio refuses to save or render while the JSON box holds text that was not applied.
- Strict review mode holds back agents' renders; Studio's Render records the open checks instead.

## Not included

Alpha export; indexed video decoding; local stem separation and generative ComfyUI workflows run from Studio (both
need models, which OpenKatana never downloads); the colour pack in the HDR route; workers or GPU for `render_scene3d`
and HDR finishing; and streaming outside timeline renders. See [limits](CAPABILITY-GAPS.md).

# OpenKatana 0.1.3

Six compositing effect packs, written as code: Distort, Light, Time, Blur & Sharpen, Stylize and Generate (36 new
effects), a ComfyUI node and App to preview any effect, and a reel of them all. 75 shared tools (new: `preview_effect`),
88 Comfy nodes and seven saved Apps.

## Effects

- **Distort pack**: Wave Warp, Ripple, Shockwave, Twirl, Bulge, Polar Coordinates, Kaleidoscope and
  Mirror (`local_wave_warp` ... `local_mirror`), with familiar compositing parameter names, eased keyframes on the main
  amounts, region and feather, reflect/clamp/wrap edges and antialiased high quality. A pinch (negative bulge) never
  folds the picture.
- **Light pack**: `local_deep_glow` (a multi-layer, energy-conserving bloom above a threshold, with tint and
  saturation), `local_lens_flare` (procedural flares with the 50-300mm zoom, 35mm and 105mm prime ghost sets, halo,
  rainbow ring, anamorphic streak and flicker), `local_light_rays` (rays streaming from bright areas) and
  `local_light_sweep` (a shine passing over logos and text). Nothing changes where nothing is bright enough.
- **Time pack**: Echo (all seven operators), Time Displacement (horizontal, vertical, radial, self or
  clip maps, for slit-scan and time-ripple looks), Posterize Time and frame blending. Each reads other frames of its
  own shot through a nested render that stops at the effect, so text and grades placed later are drawn once, on top;
  posterize time followed by echo gives a stop-motion trail.
- Blur & Sharpen pack (orders 50-57): `local_gaussian_blur` (blurriness, both / horizontal / vertical, repeat_edge_pixels), `local_directional_blur`, `local_radial_blur` (spin, and zoom that reads toward the centre; low / high quality), `local_camera_lens_blur` (iris polygons with rotation and roundness, highlight gain / threshold bokeh, horizontal / vertical / radial or clip blur maps with focal distance and invert), `local_unsharp_mask` (amount, radius, threshold), `local_channel_blur` (per-channel blurriness) and `local_tilt_shift` (a sharp focus band with feather, angle and saturation boost). Main amounts take eased keyframes, and every effect supports `at` (all but tilt-shift also take region / feather). The Gaussian is separable and continuous down to sub-pixel sigma, so keyframed blurs never step or stall, and one-axis blurs never mix rows. Lens blur keeps the average brightness, and zero amounts leave the frame bit-identical. Every effect stays within about 1 s per 1080p frame.
- Stylize pack (`openkatana/web/fx_stylize.js`, orders 60-65): `local_rgb_split` (linear or radial chromatic aberration; red and blue move by exactly `amount` px at 1080 in opposite directions and green stays; edges, radial high quality), and Motion Tile (`local_motion_tile`: tile centre and size, output size, mirror edges, column or row phase), Find Edges (`local_find_edges`: pencil lines on white, or inverted to bright lines on black, with blend), Emboss (`local_emboss`: direction, relief, contrast, blend), Mosaic (`local_mosaic`: exact uniform blocks, average or sharp centre colour) and Scatter (`local_scatter`: amount, grain, fixed or boiling seed). Standard parameter names; keyframable main amounts with eases; `region`/`feather` and `at` on all six. Zero amounts and 100% tiles leave the picture bit-identical. Tiles far larger than the frame render correctly at any resolution, within the time budget.
- **Generate pack**: seven local generator effects, each drawn over the picture with a blend mode (normal, add, screen, multiply, overlay, soft_light, color_dodge and the other canvas composite modes) and a keyframable opacity from `at`:
  - `local_fractal_noise`: Fractal Noise with basic, turbulent_smooth and turbulent_sharp types; block, linear, soft_linear and spline noise; invert, contrast, brightness and the clip, soft_clamp and wrap overflows; rotation, scale and offset; fractional complexity with sub influence, scaling and rotation; evolution plus speed at a steady pace; an exact `cycle` loop through 4-D noise; seed and tint. It is computed at most 480 px wide.
  - `local_cell_pattern`: Cell Pattern with bubbles, crystals, plates and tubular; disperse, size, offset and a looping evolution.
  - `local_gradient_ramp`: linear or radial, with ramp scatter.
  - `local_four_color_gradient`: four keyframable points and colours, with blend and jitter.
  - `local_grid`: anchor, width and height, border, feather, invert and colour.
  - `local_radio_waves`: circle, square or polygon waves from a moving producer, with frequency, expansion, lifespan, a start-to-end width taper, and fade in and out.
  - `local_lightning`: Advanced Lightning with the strike, breaking, bouncy, omni and anywhere types; keyframable conductivity; a core inside a two-layer glow that holds its strength out to its radius; forking, decay, turbulence, seed and flicker.

  Opacity 0, or a time before `at`, leaves the frame bit-identical. Every effect costs well under 1.5 s per 1080p frame.
- **Effect packs**: effects can now ship as packs (`web/fx_*.js` with a Python validator); the engine awaits them and
  gives time effects the shot at other frames.

## ComfyUI and agents

- **`preview_effect`**: a short MP4 and a six-frame contact sheet of any shot effect, the packs included, on a moving
  test card (grid, shapes, text, a light spot, a bouncing ball, a frame counter), a project image or a video excerpt.
  Text effects use the project's fonts or a bundled OFL font. In ComfyUI it is the **OpenKatana · Preview effect** node.
- Easier to find and try effects: a seventh saved ComfyUI App, "06 Preview an effect", runs preview_effect on its own node. You set the project ID, an effect name (default local_twirl), its params as JSON (default a Twirl eased in and out over 1.5 s) and an optional project image or video. It renders a short preview video and a 6-frame contact sheet of only that effect, and leaves the timeline untouched. The installer copies it with the other six Apps. examples/effects_reel.py with examples/effects_reel.json rebuilds the README effects reel (effect-packs.mp4 plus a GIF) with one command, drawing its own test plate. The agent skill now points to the compositing effect packs and suggests preview_effect for checking a look first. A new test validates a preview of every registered local effect with its defaults, so a pack with a broken default is caught.

## Docs

- The README says why OpenKatana is different and how it is built, and shows the new effects; the launch-film
  Koji clip now credits its Suno music.

# OpenKatana 0.1.2

Compositing-grade displacement, texture overlays and frame-level reference matching. 74 shared tools (two new:
`shot_sheet` and `eye_sheet`) and 87 Comfy nodes.

## Effects

- **`local_turbulent_displace`**: Turbulent Displace (fractal-noise warping) for plates,
  graphics and type, with its controls: turbulent, bulge and twist (each with a
  smoother mode), horizontal, vertical and cross displacement; amount, size,
  complexity (fractional, 1-10), evolution and offset with keyframes and eases (Easy
  Ease, hold, cubic-bezier); Cycle Evolution for seamless loops; pinning including the
  locked pins; antialiased high quality; edge reflect, clamp or wrap. Extras: a
  stepped boil, drift and a feathered region for one word.
- **`local_displacement_map`**: Displacement Map. Another clip's red,
  green, blue, alpha, luminance, hue, lightness or saturation (or full / half / off)
  moves the picture, with separate horizontal and vertical amounts, stretch, centre or
  tile fit and wrap-around edges, so real heat-haze, glass and water plates bend the
  footage.
- **Timeline `overlays`**: texture plates (dust, scratches, light leaks) with 13 blend
  modes, keyframed opacity, their own picture rate (24p on a 60-fps canvas), black
  floor, tint and fit; and **adjustment layers** that grade everything beneath them at
  a partial strength.
- **`local_curve`**: a cut transition given frame by frame (scale, offset, blur, glow,
  exposure), as measured from a reference.
- Hooks declare the images they need with `prepare()`; each is recorded with its
  SHA-256 in the input manifest and the receipt.

## Reference analysis

- Every reference is analysed at **60 fps**, never lower, so every motion is caught.
  `analyze_reference` `measure` runs on a 60-fps clock and returns cuts versus
  exposure dips, picture cadence, look per shot, texture speck rate and the median cut
  transition as `local_curve` arrays.
- `compare_reference` adds a side-by-side video and a look comparison; `shot_sheet`
  numbers the shots of a render or reference; `eye_sheet` crops the eyes across a take.
- Timelines with NaN or Infinity anywhere are rejected; previews flag flat frames.

# OpenKatana 0.1.1 — early access

Six ComfyUI Apps and 85 nodes, an effects playbook for agents and complete
installable packages. Watch the [one-minute demo](https://youtu.be/sZys4qLAprw).

## ComfyUI

- **00 Full workflow** puts every App in one graph: one project ID feeds Open
  Studio, video, music and photo uploads, Make edit → Render to video, a 3D
  starter and any of the 72 tools. New installs and agents open it first.
- Video, Music and Photo upload nodes bring the integration to 85 nodes. Empty
  media slots are skipped instead of failing the run.
- Running Open Studio opens Studio in its own app window.
- Make edit's `extra_media_ids` accepts one connected media ID as well as a
  JSON list.
- Preflight accepts autogrow ports whose template input is optional, required
  autogrow containers and V3 MatchType links, so graphs with core nodes such as
  ReferenceMultiLatent, BatchImagesNode and ComfySwitchNode pass.

## Comfy Cloud and the Comfy SDK

- Cloud submissions pass `COMFY_API_KEY` to partner (API) nodes, which
  previously failed with "Unauthorized: Please login first to use this node".
  The key is not written to job files.
- The local Comfy SDK client is built without credentials, so local and private
  endpoints do not receive the cloud API key in an Authorization header.

## Agents

- The [effects playbook](EFFECTS-PLAYBOOK.md) covers motion and camera, light,
  texture, colour, text and interface techniques, with how a launch film used
  each one. Agents read it before planning every edit so they know the full
  palette; nothing in it is compulsory and the user's brief decides. Setup
  installs a copy beside the project skill and preserves customized copies.

## Packaging and checks

- Version 0.1.1 is published on the [Comfy Registry](https://registry.comfy.org/nodes/openkatana).
  Installation of explicitly selected version 0.1.1 through Manager passed
  with a fresh editor environment. Registry review was still pending on
  2026-10-29; default/latest installation remains unverified. See the
  [installation steps](COMFY_APPS.md#comfy-registry-and-manager).
- Wheels include the effects playbook, the complete Comfy example script with
  its source media and credits, the README visuals and the ComfyUI node installer.
- A clean-wheel check creates a fresh environment, verifies installed
  resources against the source files, renders both bundled examples and exercises
  Studio outside the source checkout. It runs on the Windows and Linux CI matrix.
- The README opens with the demo, and the node installer points new users to
  00 Full workflow.
- Hosting estimates separate a ten-reviewer CPU demo from optional model
  generation. The hosted pilot remains experimental and undeployed.

FFmpeg and a browser are separate prerequisites. This is not a standalone desktop
installer. macOS and production hosting remain unverified. See [setup](SETUP.md)
and [publishing](PUBLISHING.md) for release checks and installation.

# OpenKatana 0.1.0

Turn photos, footage and music into an editable film through Studio, CLI/MCP or
ComfyUI Apps. This release provides 72 shared tools, five Apps and 82 Comfy nodes.

- Typed IMAGE, VIDEO and AUDIO import, recipe editing, full VIDEO export and
  bounded IMAGE previews connect model outputs to the editor.
- Optical flow runs in OpenKatana's environment; ComfyUI does not need OpenCV.
- Manager Git-URL installs load the repository root. Installer configuration
  carries the browser path, including installed Playwright Chromium.
- A bundled eight-second example produces a real edit without an agent or models.
- A real LTX-2.5 Cloud sample, exact MIT-licensed generation graph and local
  ramp/freeze editing example are included. Repeating the edit needs no credits.
- A generated [tool reference](TOOLS.md) lists all 72 tools by area.
- Font sources are pinned upstream; public validation receipts omit local paths.
- The hosted pilot remains experimental and undeployed. No hosting or model
  generation is started by installation.

See [validation](VALIDATION.md), [setup](SETUP.md) and [limits](CAPABILITY-GAPS.md).
Generative weights, FFmpeg and Chromium are not bundled. macOS is untested.
LTX-2.5 inference and the subsequent local edit were tested as separate stages.
OpenKatana's own Comfy Cloud submission (`comfy-submit`, then `comfy-collect`)
was tested separately with the LTX-2.5 graph; local LTX inference was not tested.
This functional smoke test does not establish competition bonus eligibility.

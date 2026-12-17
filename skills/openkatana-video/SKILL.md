---
name: openkatana-video
description: Create, edit, render and inspect videos with OpenKatana's CLI or MCP, including authored 3D animation, compositions, footage edits and audio. Use when the user asks to work with OpenKatana.
---

# OpenKatana video production

If not yet set up, read `docs/SETUP.md` in the OpenKatana checkout and run
`python scripts/setup.py`. It installs the CLI and this skill in the selected
project. Resume the reported project using its Python environment; do not create
a new project for every session. No account or platform-specific connector is
required. CLI is the default; MCP is optional.

## Know your toolbox, then follow the brief

Before planning an edit, learn everything you can use:

- `get_capabilities` (or `openkatana tools`) lists the installed tools.
- The **effects playbook**, `references/effects-playbook.md` beside this skill
  (or `docs/EFFECTS-PLAYBOOK.md` in the checkout), covers the full palette:
  eased keyframes, speed ramps and optical-flow slow motion, camera moves,
  turbulence and displacement, glow, 3D camera and object blur, opacity,
  colour invert, textures, grain and grading, flicker, text and interface
  scenes, with how a real launch film used each one.
- The `timeline`, `composition`, `scene3d`, `webgl` and `animation` guides give
  the exact fields. Overlays are compositing layers (transforms, feathered masks,
  track mattes, nested timelines), and `cam.keys` animates a camera move.
- `track_object` and `cam.follow` keep a subject framed, clip `tracks` pin text
  (`anchor: "track"`) and stickers to an object, and `auto_reframe` proposes another aspect ratio. `transcript_edit` cuts dialogue by its transcript.
- Each render receipt's `qa` reports flash risks, text contrast and overlap, A/V
  sync and clipping. Read it, then check the frames it points to.

Shot effects include seven packs with standard compositing parameter names:
Distort, Light, Time, Blur & Sharpen, Stylize, Generate and Colour (39 effects, the Colour pack with
`.cube` LUTs and curves), and a project can add its own GLSL shader plugins. The playbook has a recipe for each. To check a look before committing it
to the timeline, call `preview_effect` with the effect name and its params: it
renders a short video and a contact sheet of that one effect on a moving test
card or a project picture, and leaves the timeline untouched. Use it when it
helps; it is a check, not a required step.

Then follow the user's brief. Choose pacing, effects, fonts, sound, easing and
slow motion to suit it; nothing in the playbook is compulsory, and a quiet edit
can use none of the high-energy effects. When the user asks for a high-energy,
aura-farm or launch-film edit, use the playbook's launch-film style as the
reference. Analyse every reference video at 60 fps, never lower: at 60 fps you
catch the full motion (whips, flashes, one-frame cuts, shakes, blur trails, speed
ramps and the shape of every ease). A source shot at a lower rate repeats frames
at 60; analyse them all anyway. Study frames at a readable size, not thumbnails.
`analyze_reference` with `measure` reads cuts and exposure dips, picture cadence,
look, texture speck rate and the median cut transition (as `local_curve` arrays)
on that 60-fps clock; verify each on the frames. For textures, use real texture footage as timeline
`overlays`, not drawn imitations; `shot_sheet` lets the user name shots by number.
Ask for missing assets only when
they matter to the requested result. Respect accessibility and reduced-motion
needs.

With a wheel installation, guides and examples live in
`<Python environment>/share/openkatana/`; setup reports this as `resources`.
Use `openkatana setup --project projects/my-film` with the installed interpreter.
There is no source checkout or `scripts/setup.py` requirement for this route.

When the user works inside **ComfyUI Apps**, read `docs/COMFY_APPS.md` (or
`read_guide(topic="comfy-apps")`). On first launch, open **00 Full workflow**
first: it shows every App in one graph. The installed Apps share the same AgentAPI and
workspace as Studio/CLI/MCP. Use the project and interpreter returned by **Open
Studio**, not a new parallel project. Local Apps reject paid/cloud execution.
Model operations may return an adapter background job: inspect its result and
the nested model receipt before calling it complete. Preserve request IDs and
collect existing jobs; do not resubmit to make a pending status disappear.

For a model-to-edit graph, connect decoded IMAGE frames or native VIDEO to
`OpenKatanaImportMedia`, its media/music IDs to `OpenKatanaMakeEdit`, and the
saved result to `OpenKatanaRenderVideo.after`. Keep all project IDs identical.
Connect only one image/video source; optional AUDIO supplies the soundtrack.
The VIDEO output contains the complete render; IMAGE is a sampled preview batch.
The fifth saved App and `examples/comfy/` show these connections. LTX's example
needs separately installed weights; a schema pass is not an inference test.

For long or high-resolution renders, pass `workers="auto"` (or a count) and
`stream=true` to `start_render`: frames render in parallel browsers and go
straight into FFmpeg, with the same frames and video as the default render and
no PNG files on disk. Keep `stream` off when you need the rendered frames.
`encoder="auto"` uses the first hardware H.264 encoder that works (NVIDIA, Intel,
AMD, Apple), else libx264; name an encoder such as `libsvtav1` (AV1) only when
the brief asks for that codec. `gpu` is opt-in because it changes pixels
slightly. See `docs/RENDERING.md`.

Discover the installed capabilities with `openkatana tools` / `get_capabilities`.
Read `read_guide(topic="agent")` and the relevant guide before forming arguments.
CLI and MCP share the same operations; use whichever the current agent supports.
For CLI calls, write UTF-8 JSON and use
`openkatana call TOOL --workspace WORKSPACE --arguments arguments.json`.
Create a project once, then resume it; keep real job IDs and receipts.

Choose the route from the requested output:

- Footage edits, retiming, effects and audio: `timeline` guide.
- Responsive motion graphics, multilingual text and original plugins:
  `composition` guide.
- Declarative WebGL 3D, model imports and morph geometry: `scene3d` guide.
- Code-authored WebGL films, custom geometry/displays and camera choreography:
  **`webgl` guide**, `create_webgl_kit` → `render_scene3d`. Bundled Three.js
  supports a procedural browser route without Blender or generation models.
- Detailed procedural Blender scenes, cut-safe camera movement, tracking,
  dynamic LED displays and chunk assembly: **`animation` guide**.
- Model assets: `comfy-models` guide. Local execution is the default. Paid use,
  uploads and model downloads require the user's applicable authorization.
  Do not assume a previous project's budget or image/video model choice applies.

For authored Blender work, `create_animation_kit` supplies an editable generic
scene and recipes. Replace its creative content to match the brief. Blender is
separately installed; `render_blender` is OpenKatana's bridge, not a remote
renderer. Python scene scripts require explicit `trusted_script=true` and execute
normal trusted local code. Use `openkatana.blender_helpers` from those scripts;
the bridge makes the installed package available without personal path edits.

The animation guide documents camera paths, geometry/material helpers,
`build_display_atlas`, `synthesize_score`, `assemble_blender_clips`,
`analyze_render_motion` and `analyze_camera_motion`. They are reusable functions
and operations, not a mandate to make every video a product film. Use the existing
composition/shaping routes for full text; LED dot glyphs have a limited inventory.

Choose WebGL for browser-authored rasterized scenes and Blender for existing
Blender assets, Cycles/path tracing or Blender-specific features. Both render
locally without a generation model. Do not assume every 3D brief needs Blender,
or promise identical output from different renderers. For custom WebGL, review
the local ES module, declare its dependency files and render with
`trusted_script=true`. Use absolute time, including fractional shutter samples.
`render_scene3d` supports inclusive `start`/`end` chunks; `assemble_render_clips`
validates their receipts and also accepts Blender clips. Use `contiguous=false`
only for deliberately independent shots. Both routes feed the same timeline.

Preserve these demonstrated production invariants:

- One absolute master-frame clock; native rendering at the requested fps.
  Camera schedules may use a separate explicit time base.
- Cut boundaries use protected camera steps. Adding trackers must change only
  their influence curves, not linearize every target/location key.
- Smooth a camera tracking proxy around mechanical snaps when appropriate;
  leave intentional object motion intact. Cache deterministic follower samples.
- Verify chunk order, source ranges, dimensions and fps. Assembly returns a
  proposal; retain existing audio/overlays deliberately and save with a revision.
- Render previews and inspect motion, text, edges and audio. Flow/jolt flags are
  candidates, not aesthetic verdicts. Inspect flagged frames, fix the source,
  rerender affected chunks and check the final encode. Do not claim listening
  review if the client cannot play audio.

Record actual tool calls, sources/licenses, costs, fixes and unresolved issues.
Distinguish generated reference images from pixels included in the final film.
Keep reusable code and declared dependencies in the project; avoid undeclared
private-directory dependencies. Publish only when the user requests publication;
agent review is not human approval or a guarantee of output quality.

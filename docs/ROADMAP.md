# Development plan

This tree, still versioned 0.1.3, has 83 shared MCP/CLI operations, local
Studio, timeline editing, audio, responsive compositions/plugins, advanced text,
WebGL and optional Blender authoring, HDR finishing and Comfy model workflows.

Added since the 0.1.3 release (not yet released, each with tests and docs):

- Rendering: parallel workers (also for page renders and compositions), streamed encoding, hardware encoders, ProRes
  and DNxHR delivery masters, a render queue with a memory budget, and batches ([RENDERING](RENDERING.md)).
- Studio: live updates, history with undo and redo, an effect inspector with a keyframe curve editor, timeline lanes
  (roll, trim, razor, snapping), safe zones, title drag, sticker handles, track and matte overlays, frame comments,
  scopes, transcript editing and preview proxies ([STUDIO](STUDIO.md)).
- Color and audio: LUTs, curves and scopes; per-track processing with a de-esser, echo and reverb sends, stems and
  audio-reactive values.
- Templates: `.oktemplate` packages filled from rows ([TEMPLATES](TEMPLATES.md)).
- Tracking: object tracks, a follow camera, automatic reframing, and text and stickers pinned to tracked objects.
- Captions: lyrics aligned to transcribed word timings ([EDITOR_TOOLS](EDITOR_TOOLS.md)).
- Shader plugins: GLSL effects and transitions ([SHADERS](SHADERS.md)).
- Compositing: overlay transforms, feathered Bezier masks, track mattes, masked adjustment layers, nested timelines
  and keyframed cameras ([TIMELINE](TIMELINE.md)).
- Render QA: localised and red flashes, text contrast and overlap, A/V sync and clipping
  ([RENDERING](RENDERING.md#render-qa)).

Current release priorities:

1. Validate installation and the portable agent setup on fresh environments.
2. Review Studio usability and actual output with human editors.
3. Exercise longer footage, varied frame rates/resolutions, occluded tracking,
   matte edges, multilingual typography and audio synchronization.
4. Expand optional-model and glTF-extension coverage with licensed fixtures.
5. Review dependency notices, release artifacts and CI results for each release.

See [capabilities](CAPABILITY-MATRIX.md), [known limits](CAPABILITY-GAPS.md) and
[validation](VALIDATION.md). New feature claims require tests of that behavior;
a successful small fixture does not establish universal support or quality.

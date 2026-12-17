# Capability boundaries

OpenKatana supports local editing, authored 3D, morphs, compositions, advanced
text and model-workflow integration. The following limits remain explicit:

- **Model quality:** reference conditioning is not a guarantee of identity,
  semantic reconstruction or artifact-free motion. Availability and licensing
  depend on the installed model. Paid transport has offline integration tests;
  no broad live paid-provider certification is claimed.
- **3D assets:** the GLB/glTF route is tested with skin animation and morph
  targets, but not every extension or compressed asset. Blender can handle
  additional workflows; arbitrary rig transfer, cloth/fluid bakes and scripts
  require scene-specific verification.
- **Morphs:** image morphing uses correspondences and triangle warps. Solid
  morphs use sampled implicit geometry. Neither is semantic video generation.
- **Plugins:** the supported extension format is OpenKatana API 1. Native binary
  plugin ABIs and arbitrary foreign project formats are not supported.
- **HDR:** a separate high-precision finishing route is available. Canvas
  timelines remain SDR; dynamic HDR metadata and every-effect HDR compositing
  are not supported.
- **Typography:** composition text supports contextual shaping. Legacy timeline
  letter effects use codepoints. Arbitrary script/font combinations need review;
  automatic exact font identification and OCR reconstruction are not included.
- **Automatic repair:** motion measurements are candidates for review. The
  automatic revise loop makes bounded camera changes, not general creative
  rewrites or guaranteed reference reconstruction.
- **Tracking/mattes:** fast motion, occlusion, multiple faces and complex edges
  need visual checks. Some semantic workflows require additional weights.
- **Compositing:** a nested timeline (comp) is rendered once into a cache and played as a clip: its sound is not
  mixed, its picture is opaque, and changing it renders it again. Studio's first preview of a new or changed comp
  waits for that render: about 30 s for two seconds of 1080p on the test laptop. Saves are not held up meanwhile, and
  another process that needs the same comp waits for that render instead of making its own. A changed comp is
  rendered beside the old frames and swapped in when complete, so a render still playing them keeps finding
  them (if its inputs change mid-render, it can play old frames up to the swap and new ones after). Later previews check
  the cache by file size and time. Transforms have no motion blur, and masks and
  mattes work in canvas space. There is no 3D layer space beyond the WebGL and scene routes.
- **Preview proxies:** clips are folders of frames, so a proxy is made by reading every frame once. There is no
  on-demand indexed decoding of video files, and renders always read the full frames.
- **Object tracking:** the tracker matches templates (no learned model). It follows a subject that keeps its look,
  and finds it again after a brief occlusion. Fast rotation, deformation, a large change of size or a long occlusion
  end in lost spans, which are listed and never invented. Text and stickers pinned to a track follow its box, not
  the object's rotation or perspective.
- **Shader plugins:** one fragment pass per plugin with no extra textures, drawn by WebGL2 on the CPU in renders
  (SwiftShader), so heavy shaders are slow ([SHADERS](SHADERS.md#limits)).
- **Transcript editing:** cuts follow the word timings of the transcript and snap to frames; a wrong timing cuts in
  the wrong place. Speakers and meaning are not analysed.
- **Lyric captions:** lyrics take the timings of the transcription, matched by spelling. Where the recogniser heard
  little (dense singing, backing vocals), words are spread by length and flagged; there is no forced alignment to the
  audio itself.
- **Audio memory:** the mix, stems, peak checks and denoise analysis read audio a second at a time. Audio-reactive
  values still build one mono signal of the whole edit (about 690 MB for an hour), and beat and onset analysis
  (`analyze_audio`) decodes the whole recording.
- **Render queue memory:** the budget uses an estimate fitted on one Windows laptop with Chrome, not a measurement of
  the running job. It does not count GPU memory or stop a render that grows past it.
- **Studio timeline:** the lanes roll cuts and trim or move titles and sticker events. They have no ripple edit, no
  audio or overlay lanes, and they leave ramped shots to the JSON box.
- **Effect inspector:** it edits the local effects in a shot's `fx`. Timeline `post` entries, layers, look effects and
  shader plugins stay in the JSON box. The curve editor keys number fields only: point keyframes, audio bindings and
  cubic-bezier eases are edited as JSON. New fields start at a placeholder, not at the renderer's default.
- **Delivery:** masters are ProRes 422 and DNxHR, without alpha: the engine draws opaque frames, so there is no
  transparent export. Whether editing applications accept the files was not tested.
- **Render QA:** the checks are advisory. A/V sync is checked at the container level, not as lip sync. Only plain
  global text is probed for contrast and overlap, and the WCAG pattern rule is not checked
  ([RENDERING](RENDERING.md#render-qa)).
- **Usability:** Studio offers all tools through its library, but advanced
  scene/composition authoring still uses an agent or CLI. It is a loopback-only,
  single-user app, with no cloud account, sync service or bundled general AI.
- **Platforms:** Windows is locally tested, and CI runs the release checks on
  Windows, macOS and Linux. Consult the actual CI result for a release commit before
  claiming it passes on a platform. A clean operating-system install and
  broad real-world media corpus remain separate validation tasks.

Use [the capability table](CAPABILITY-MATRIX.md) to select the correct route.
These limitations are not solved by a tool count or a successful sample render.

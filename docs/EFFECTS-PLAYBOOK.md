# Effects playbook

Everything OpenKatana can do to make an edit feel finished: motion and camera,
light, texture, colour, text and graphics, and interface scenes, with how a
78-second launch film used each technique. Agents read this before planning an
edit so they know every option they have.

None of it is compulsory. Choose what serves the user's brief, the source
material and the user's accessibility preferences. A quiet edit may use almost
none of it; a high-energy edit may use all of it. The user's instructions take
precedence over anything here.

The **high-energy launch-film style** is one way to combine everything below.
Use the whole style when the user asks for a high-energy, aura-farm or
launch-film edit, or says "use the high-energy launch-film preset."

Frame numbers in the reference refer to the original 24 fps edit. Pixel values
refer to a 1920×1080 canvas; brightness values use a 0–255 scale.

## Suggested workflow for a high-energy edit

### 1. Analyse every reference at 60 fps

Always extract and study each reference video at 60 frames per second, never
lower. At 60 fps you capture the full motion: whips, flashes, one-frame cuts,
shakes, blur trails, speed ramps and the shape of every ease.

- Study the frames at a readable size, never from thumbnails or half-second tiles.
- If a source was shot at a lower rate, some frames repeat at 60 fps. Analyse them
  all anyway, and never sample below 60.
- `analyze_reference` with `measure` measures cuts, cadence, look, textures and
  the cut transition on this 60-fps clock.

### 2. Identify assets the edit needs

After the analysis, list everything the reference relies on that you do not have. Ask for missing material when it affects the brief:

- fonts
- textures and overlays (dust, scratches, light leaks, film burns, paper, grunge)
- music and sound effects
- effects and presets
- stock inserts
- logos and brand colours
- interface captures

Use supplied or generated material according to the user's preferences and rights.

### 3. Work as in a compositor

OpenKatana works like a layer-based compositor. Edits in this style are built from:

- **Easy ease and keyframes.**
  - Consider eased keyframes where appropriate for position,
    scale, rotation, opacity, blur, zoom and glow.
  - Camera zooms take eases (`in3`, `out3`, `inout3`, `outback`), plus crash, pulse and
    drift moves.
  - Hook items take per-key eases (`[frame, value, 'io']`).
- **Slow motion.**
  - Use speed ramps (`speed` to `speed1`) and freezes.
  - Use optical-flow slow motion (`analyze_clip` operation `retime`), which renders real
    in-between frames instead of blending. Keep it inside one take.
- **Layers, masks and mattes.** Overlays are compositing tracks ([TIMELINE](TIMELINE.md#compositing-transforms-masks-mattes-and-comps)):
  - `transform` places a clip or comp layer (picture in picture, slides), with eased keyframes in output frames;
  - `mask` cuts it to a feathered rectangle, ellipse or animated Bezier path;
  - `matte` uses another clip's alpha or luma (a text matte, a wipe);
  - an `adjust` layer with a mask grades only part of the frame;
  - a `comp` overlay nests a whole timeline, such as a lower third used in many places.
- **Keyframed camera.** `cam.keys` moves, zooms and rolls a shot through eased keyframes in shot seconds. Add
  `cover: true` so the move never shows the plate's edges.
- **Following a subject.** `track_object` tracks a box through a clip, and `cam.follow` keeps the tracked subject
  framed. Name the track in the clip's `tracks` to pin a label (text `anchor: "track"`) or stickers to the object
  ([TIMELINE](TIMELINE.md#track-anchors)). `auto_reframe` proposes a timeline at another size (for example 9:16 from
  16:9) that keeps faces and tracked subjects whole ([EDITOR_TOOLS](EDITOR_TOOLS.md)).
- **Sound that drives the picture.** Any keyframable effect value can follow the mix or a band of it (bass, mids,
  highs), so a glow or shake pumps with the kick ([EXPANSION](EXPANSION.md#effects-that-follow-the-sound)).
- **Dialogue edits.** `transcript_edit` cuts a talking-head recording by its transcript: delete or reorder words, and
  drop fillers and long pauses ([EDITOR_TOOLS](EDITOR_TOOLS.md#editing-dialogue-by-its-transcript)).
- **The core eight effects.** Choose from this palette; an edit need not use all eight:
  1. **Turbulence and displacement.** The imperfections of the original use them to bend
     objects and effects (section 21).
  2. **Glow and deep glow.** They sit around buttons and lights, and edits use them a
     lot. Pay attention to where each glow sits and when it starts (section 8).
  3. **3D camera and object blur** (section 4).
  4. **Opacity**, for text, effects, textures and everything else in the edit. The
     percentage differs from scene to scene (section 18).
  5. **Colour invert**, whether of a colour, a texture, an opacity or the whole frame.
     In one reference scene everything was inverted: what was light became dark, and what
     was dark became light (section 17).
  6. **Textures.** They change the depth of an edit massively, so consider layering them
     (section 12).
  7. **Noise, grain and colour grading** (sections 11 and 16).
  8. **Flicker**, of lights, effects or anything else (section 9).

### 4. Also pay attention to

**The render's QA report.** Every receipt lists flash risks (whole frame, local regions and saturated red), low-contrast
or overlapping text, text over faces, A/V sync and clipping ([RENDERING](RENDERING.md#render-qa)). Fix a flash warning
before delivery unless the brief accepts the risk and says so; the rest are advice to check against the frames.

**Story and order**
- Know what each scene says before cutting it.
- The hero is your story's hero: in a win, aura-farm the winner, not the loser.
- Show the key moment itself: the win with both people in frame, not a close-up of the
  winner alone.
- Keep the story order the user asks for.

**Sound first**
- Settle the soundtrack before the picture.
- Cut the picture to the music's beats through one shared clock, so a sound and its shot
  cannot drift apart.
- One shot per beat while tension builds.

**Words**
- Use few, only the ones that land a beat.
- Never use the reference's words.
- Words can sit at low opacity so the shot reads through them, or act as coloured windows
  into an inverted frame (section 17).

**Footage**
- Never stretch or repeat footage to fill time. Use each take once, at its own speed.
- Respect hard cuts inside source clips.

**Brand**
- Use one brand colour on every switch, badge and mark, including inside screen captures
  of other apps.
- A switch glows only once it is on.
- A badge shares its label's tilt and italic skew.

**Interfaces**
- Keep UI captures vector-sharp. Never blur a UI page with a look; motion blur belongs on
  the camera whips only.
- Pace UI scenes so they can be read.

**Real over generated**
- Real footage, real recordings and real stock beat drawn graphics and synthesised
  sounds.
- Use generated voice lines only when they truly add something.

**Licences**
- Record every source.
- Credit CC BY material.
- Clear stock and music licences before release. Free music-generator plans are often
  non-commercial.

**Delivery**
- Check the final encode, not only the render.
- The AAC encoder can overshoot on sharp transients. Low-pass at about 17.5 kHz and keep
  the true peak at or below −1 dBTP.
- Verify the frame count.

**Review**
- Check every cut, not only the shot list.
- Preview frames at full size.
- Compare against the reference at the same frames.

## How to work

1. **Measure, then build.** Measure each frame: cut points, camera motion, sharpness,
   brightness, saturation, grain, vignette, letterbox, and text size and position.
   Build from the numbers.
2. **Compare at the same frames.** Before showing a render, place it beside the
   reference at the same frames, and compare the measurements section by section.
3. **Too much is as wrong as too little.** Apply an effect where the reference has it,
   at its strength, and nowhere else.
4. **Copy the craft, not the content.** Rebuild what the reference does and why, with
   the user's own story, words, footage and brand. Stop copying frame for frame where it
   fights that story; what matters is what you and the tool can make together.

## Motion and camera

### 1. Cut rhythm and time remapping

- The cut rate rises through the edit. The cold open is one take with stepped zooms.
  The logo section cuts 0.9 times per second, the punch burst 1.4, the interface scene
  3.9, the vehicle montage 4.7 and the gym 5.4. One-frame shots are common.
- Shots play at their own speeds: 0.82× in the cold open, 1.5× through a fall, with
  ramps and holds inside shots.
- **OpenKatana:** frame-accurate `shots` with `src`/`srcf`, `speed` and `speed1`.
  One-frame shots are valid.

### 2. Camera shake

- Shakes are crisp. Frames with a shake jolt are as sharp as their neighbours; the
  jolt carries no motion blur.
- Measure camera-only motion. Run phase correlation on a 4×3 grid of patches, and accept
  a frame only when at least 6 of the 12 patches agree within 15 px. Whole-frame
  correlation mistakes word stacks, moving cars, animals and falling objects for shake.
  It also misses cuts in dark footage.
- Reference shake (90th percentile of the high-pass-filtered camera path):

  | Section | Shake |
  |---|---|
  | Cold open | 1.8 px |
  | Logo and switch | 16.8 px, with hard jolts while the switch is on screen |
  | Punch burst | 13 px |
  | Dial intro | 6.8 px |
  | Vehicle montage | 1.7 px |
  | Gym | 1.9 px, with jolts only on the final scream |

- To transfer shake, replace each shot's high-frequency camera path with the
  reference's: offset = reference path − own path. Use one cover zoom per shot so that
  no edges show.
- **OpenKatana:** `cam.shake` (hits, amplitude, decay), the studio `shake` effect, and
  per-frame offsets from a project hook.

### 3. Motion blur, whips and smears

- Blur comes on its own beats: frames where the reference goes soft against its
  neighbours. There are 12 such frames in the logo section, 11 in the punch burst, 27 in
  the vehicle montage and 13 in the gym. Whip frames smear along the travel, for example
  a 4-frame horizontal smear of 60 → 220 px.
- Graphics shown over soft video must be soft as well. Through the switch segment, the
  reference's sharpness is 8–67, against 280 for crisp vector art.
- **OpenKatana:** `cam.shutter`; the studio `dirblur`, `smear`, `zoomblur` and
  `defocus` effects; and the `whip`, `push` and `slide` transitions.

- **OpenKatana Time pack:** Time effects. Echo trail: fx {"local_echo": {"echo_time": -0.067, "number_of_echoes": 4, "decay": 0.6, "operator": "maximum"}}; use "add" for glowing light trails and "composite_back" for solid ghost copies behind the subject. To echo only the picture and keep titles clean, put the echo in shot layers with "phase": "subject" instead of fx: by default (post phase) shot text and stickers are echoed too. Stop-motion trail: {"local_posterize_time": {"fps": 8}, "local_echo": {"echo_time": -0.125, "number_of_echoes": 3, "decay": 0.5}}; the echoes are the held frames, so the trail stays behind the subject. Slit-scan or time ripple: {"local_time_displacement": {"map": "horizontal", "max_displacement": 0.3, "levels": 16}}, or "radial" with a center, or "self" for brightness-driven time, or a clip id for a custom map. Choppy anime-style motion: {"local_posterize_time": {"fps": 12}}. Smear or long-shutter look: {"local_frame_blend": {"samples": 6, "shutter": 0.5}}; the trail length is shutter x (samples - 1) frames. Echo adds nothing before the edit or before the shot's source starts, so give a shot source handles (srcf > 0) if its first frames need a trail. Time effects do nothing on special shots. Cost at 1080p: about 0.4 s per frame for echo 16; stacking time displacement 16 levels with echo 16 is about 1.3-2 s per frame.

- **OpenKatana Blur & Sharpen pack:** Blur & Sharpen effects (orders 50-57). Put `local_gaussian_blur`, `local_directional_blur`, `local_radial_blur`, `local_camera_lens_blur`, `local_unsharp_mask`, `local_channel_blur` and `local_tilt_shift` in a shot's `fx` (or `layers`, or `post`); `true` uses the defaults, and each starts at `at`. All main amounts take eased keyframes, and every value gives its own result (sub-pixel blurs included), so keyframed blur-ins move smoothly from the first frame.
      - Defocus-in title: `{"local_gaussian_blur": {"blurriness": [[0, 60], [.6, 0, "out3"]]}}`.
      - Whip smear: `{"local_directional_blur": {"direction": 90, "blur_length": [[0, 0], [.1, 120, "in"], [.25, 0, "out"]]}}`.
      - Speed-ramp punch-in: `{"local_radial_blur": {"type": "zoom", "amount": [[0, 0], [.15, 60], [.4, 0]], "quality": "high"}}`. Zoom streaks shapes outward from `center`.
      - Depth of field with bokeh: `{"local_camera_lens_blur": {"blur_radius": 40, "map": "vertical", "focal_distance": 255, "iris_shape": "hexagon", "highlight_gain": 40, "highlight_threshold": 220}}`. Lights become hexagons while the base keeps its brightness. Use a clip id as the map for a real depth pass.
      - Crisp detail: `{"local_unsharp_mask": {"amount": 80, "radius": 1.5, "threshold": 4}}`.
      - Chromatic soft fringe: `{"local_channel_blur": {"red_blurriness": 12, "blue_blurriness": 4}}`.
      - Miniature city: `{"local_tilt_shift": {"center": .55, "band": .2, "blur_radius": 40, "saturation": 1.35}}`.
      - Cost at 1080p: at most about 1 s per frame, for a spin of 100 degrees round a corner on high quality; most settings take 0.1-0.5 s.

### 4. 3D camera and object blur

- Interface elements move in 3D:
  - A video card flies in, tilted, with motion blur (frame 431).
  - A link pill is thrown in perspective (1256).
  - The chat card bends as it unfolds (268).
- Depth of field softens whatever is out of focus.
- **OpenKatana:** compositions (CSS 3D `transform`, `filter: blur`), `scene3d` with
  `motion_blur {samples, shutter}`, and canvas pages with sub-frame accumulation.

### 5. Crash zooms and punch-ins

- The cold open zooms in over 22 measured steps, with per-frame factors of 1.006–1.040.
  Each step has its own motion blur.
- **OpenKatana:** per-frame shots with `cam.zoom` and `shutter`, and the `zoom`
  transition (`through` or `punch`).

### 6. Environmental motion blur

- On the drone chase, the background is heavily blurred around a sharp vehicle (radial
  blur). Side passes are blurred only mildly, and the start line not at all. Do not
  spread this blur across every vehicle shot.
- **OpenKatana:** masked directional or radial blur (project hook), and the studio
  `zoomblur` and `dirblur` effects.

## Light

### 7. Exposure flashes

- Transitions arrive blown out and recover over 1–3 frames (brightness ×3.0, ×1.5,
  ×1.08). White haze frames sit between shots.
- **OpenKatana:** the `flash` transition (`mode` exposure, screen, add or invert) and
  the studio `exposure` effect.
- A cut that opens with a shake, a defocus and a deep glow together, frame by frame:
  `local_curve` (scale, offset, blur, glow and exposure arrays from the shot start).
  `analyze_reference` `measure: ["transitions"]` returns the reference's own curves in
  that form; as a timeline `post` entry every shot opens with it.

### 8. Glow and deep glow

- Glow hugs interface elements and type, and its placement matters:
  - A lime halo of about 20–30 px follows the rounded edge of the switch pill and its
    knob (184).
  - The send button has a soft red halo of about 60–80 px and a bright pink rim (500).
  - A large blurred lime-to-cyan bloom sits behind a chip (412).
  - A tile glows, with a magenta bloom behind it (552).
- Deep glow is several radii added together (tight, medium and wide), coloured from the
  element itself.
- **OpenKatana:** the studio `glow` effect (`radii`, `weights`, `tint`), `contour_glow`
  and `bloom`. For per-element glow, use pages or compositions (`box-shadow`,
  `filter`).

- **OpenKatana Light pack:** Light effects (`local_deep_glow`, `local_lens_flare`, `local_light_rays`, `local_light_sweep`) go in a shot's `fx` (or `layers`, or `post`); `true` uses the defaults, and each one starts at `at`.
  - Glow a neon sign, sparks or a sun: `{"local_deep_glow": {"threshold": .7, "radius": 200, "exposure": 1.5}}`. Exposure 1 adds the bright parts once, so raise it for hotter blooms. On bright plates (sky, white backgrounds) set the threshold above the background's brightness.
  - Flare on a light: `{"local_lens_flare": {"position": [[0, [.2, .3]], [2, [.6, .3]]], "lens": "35mm_prime", "streak": .5}}`. Keyframe `position` to follow the light.
  - God rays from a window or sun: `{"local_light_rays": {"center": [.7, .2], "length": .6, "threshold": .5}}`.
  - Logo shine: `{"local_light_sweep": {"d": .8, "angle": 30, "width": 120, "reception": "luma", "at": .5}}`.
  - `tint` and `color` take "#rrggbb", rgb(), [r,g,b] or a "$palette" name.

### 9. Flicker

- Light flickers inside shots:

  | Section | Brightness pulses |
  |---|---|
  | Logo section | ±7–22 |
  | Vehicle montage | ±8–14, plus single flash frames |
  | Gym | up to ±44 |
  | Fire-lit finale | up to +86 |

- Effects flicker too: glows, light leaks and words switch on and off.
- **Measure:** a frame's mean brightness minus the 5-frame median, inside one shot.
- **Transfer:** apply the reference frame's brightness ratio (frame ÷ 5-frame median) to
  the same output frame as a one-frame exposure change. Skip shots shorter than five
  frames, first frames of shots, and frames that are already flashes or negatives.
- **OpenKatana:** `film_overlay.flicker` and text `flicker`. A measured transfer runs as
  per-frame exposure keys from a project hook; a built-in transfer is a gap.

### 10. Flares and light leaks

- Sun flares with streaks across close-ups, and coloured leaks (magenta, warm) at the
  frame edges.
- **OpenKatana:** the `light_leak` effect and transition.

## Texture

### 11. Grain and noise

- Every shot carries grain, at a level set by its section. Measured grain metric:

  | Section | Grain |
  |---|---|
  | Cold open | 0.86 |
  | Logo | 0.40 |
  | Punch burst | 0.85 |
  | Interface | 0.17 |
  | Vehicle montage | 1.38 |
  | Album | 0.54 |
  | Gym | 1.92 |

- **OpenKatana:** the studio `grain` effect (`sigma` ≈ grain standard deviation ÷ 104 at
  mid grey; `size` scales with W/1080) and `film_overlay`.

### 12. Texture overlays

- Textures give the edit depth:
  - crumpled paper or marble inside letters (752)
  - speckle grain inside a word (641)
  - halftone dots in the logo burst (128)
  - grunge over a red-tinted crowd (752)
  - dust, scratches and lens dirt over bright frames
- Blend by texture type:
  - **Screen:** dust, scratches, sparks, embers, fire and leaks shot on black.
  - **Multiply:** grunge and paper.
  - **Overlay:** halftone.
- Film dust changes every two frames, with a random offset and flip each time.
- Lens textures (dust, dirt, leaks) do not shake with the picture. Scene textures
  (sparks, fire) do.
- **OpenKatana:** a timeline overlay of `type` `clip` plays a texture video over the
  finished frame (TIMELINE.md "Overlays"):
  - `blend` screen for plates shot on black, multiply for paper and grunge, overlay
    for halftone; `opacity` (or keyframes) for the strength.
  - `fps` steps the plate to its own picture rate: 24 on a 60-fps canvas gives the
    2-3 cadence of a 24p overlay. `analyze_reference` `measure: ["textures"]` reads
    the reference's speck rate.
  - `floor` cuts a hazy plate's black level so screen does not lift the blacks; `tint`
    colours it.
  - A plate that moves too fast: make a slow-motion copy with `analyze_clip` `retime`
    and play it at speed 1.
  - Use real texture footage. Drawn dust and scratches read as fake.

  - A glass, water or heat-haze plate can bend the picture instead of lying over it:
    `local_displacement_map` (section 21).

  Also `local_halftone` and `film_overlay` (dust, scratch, weave). Inside letters, a
  hook masks the texture to the glyphs and multiplies it over their paint, loading the
  texture frames with `prepare()`.

### 13. VHS/CRT degradation and scanlines

- Green-black monochrome, low resolution, heavy noise and lifted blacks. Fine CRT
  scanlines (2 px period) run with a horizontally stretched glitch over a close-up
  (860–880).
- **OpenKatana:** the studio `tape` effect (`res`, `vres`, `chroma_shift`, `noise`,
  `head`). Scanlines are a gap.

### 14. Period looks (1970s soft-focus sepia)

- A warm yellow cast, faded blacks, glowing highlights, soft focus and coarse grain
  (975–991).
- **OpenKatana:** a grade (`temp`, `split`, `fade`) with `bloom`, `blur` and `grain`.
  The `film_print` and `golden_hour` presets are close.

### 15. Particles, speed lines and illustrated footage

- Sparks, embers, smoke and fire over the footage; manga speed lines on slashes; and
  2D cel-shaded footage in the finale.
- **OpenKatana:** `local_speed_lines`. Particles come from overlay clips (timeline
  `overlays`) or a particle hook. Cel-shaded footage comes from generation.

- **OpenKatana Generate pack:** Generate effects (`local_fractal_noise`, `local_cell_pattern`, `local_gradient_ramp`, `local_four_color_gradient`, `local_grid`, `local_radio_waves`, `local_lightning`) go in a shot's `fx` (or `layers`, or `post`). `true` uses the defaults. Each one draws over the picture with `blend` and `opacity` (keyframable) from `at`.
      - Drifting smoke or haze: `{"local_fractal_noise": {"fractal_type": "turbulent_smooth", "tint": "#ffb070", "blend": "screen", "opacity": .5, "contrast": 150, "brightness": -20, "speed": .1, "scale": 300}}`.
      - Light leak: the same idea with `"blend": "add"`, a warm `tint`, `"scale": 800` and a low `complexity` (2).
      - Seamless looping texture: add `"cycle": 1` with `"speed": .25`, which loops exactly every 4 s.
      - Organic overlay on footage: `{"local_cell_pattern": {"cell_pattern": "tubular", "blend": "overlay", "opacity": .4, "speed": .2}}`.
      - Sky or vignette tint: `{"local_gradient_ramp": {"start_color": "#203060", "end_color": "#000000", "blend": "soft_light"}}`, or `"shape": "radial"` from the subject; add `ramp_scatter` .3 against banding.
      - Colourful backdrop or grade wash: `{"local_four_color_gradient": {"blend": "overlay", "opacity": .6}}` with your own four colours.
      - HUD or blueprint lines: `{"local_grid": {"width": 120, "border": 2, "color": "#60c0ff", "blend": "add", "opacity": .5}}`.
      - Signal pulses from a point (a phone, a beacon): `{"local_radio_waves": {"producer": [.5, .4], "frequency": 1.5, "expansion": 400, "lifespan": 1.5, "end_width": 0, "stroke_color": "#80e0ff", "blend": "add"}}`.
      - Lightning strike: `{"local_lightning": {"origin": [.5, 0], "direction": [.45, .8], "conductivity": [[0, 0], [1, 6]], "glow_opacity": .8, "glow_radius": 120, "blend": "add"}}`. Use `"flicker": 3` to strobe it, and keyframe `opacity` for the flash.
      - Cost at 1080p: grid and radio waves are near free; the others add about 0.15-0.4 s a frame at their heaviest settings (fractal noise at complexity 20 with cycle, cell pattern at size 2).

## Colour

### 16. Grading per shot

- Each section has its own look, and single shots break it: mono, red and sepia
  duotones, deep red, a navy frame, blown "hot" frames, pale frames and teal frames.
- Measured targets:

  | Section | Median brightness | Saturation | Vignette (corner/centre) |
  |---|---|---|---|
  | Cold open | 93 | 58 | none |
  | Logo | 38 | 116 | 0.20 |
  | Punch burst | 49 | 49 | 0.17 |
  | Vehicle montage | 51 | 60 | 0.82 |
  | Gym | 21 | 27 | 0.67 |

- **OpenKatana:** the studio `grade` and `duotone`, `vignette`, and the presets.
- **OpenKatana Colour pack:** `local_lift_gamma_gain`, `local_curves` and `local_lut` go in a shot's `fx` (or `post`
  for the whole edit). They grade before letterbox bars, so bars stay black. Every one takes `mix` (`intensity` for
  the LUT), keyframable, to ease a grade in.
  - Warm the mids and cool the shadows: `{"local_lift_gamma_gain": {"lift": [0, 0, .04], "gamma": [1.08, 1, .95]}}`.
  - Crush the blacks and soften the highlights (an S-curve): `{"local_curves": {"master": [[0, .02], [.25, .18], [.75, .85], [1, .96]]}}`.
  - A show LUT on every shot: `{"post": {"local_lut": {"lut": "luts/show.cube", "intensity": .8}}}`. The LUT works
    on the display picture, so pick one made for Rec.709, not a log-to-Rec.709 conversion LUT.
  - Check the result with `video_scopes` (waveform, vectorscope, RGB parade, histogram) on the render or a still.
  - To make one shot sit with another, `match_color` proposes both grades from frames of each shot
    ([EDITOR_TOOLS](EDITOR_TOOLS.md#matching-one-shots-colour-to-another)). Paste either one into the shot's `fx`,
    then adjust by eye.
- **Shader plugins:** when no built-in effect or transition does what the brief needs, a project can carry its own GLSL
  shader with declared parameters. Use it as `local_shader` in `fx`, `post` or a layer, or as a `shader` transition.
  Its parameters are checked against the plugin's manifest and take keyframes like any other effect. Preview it with
  `preview_effect` before putting it in the timeline. docs/SHADERS.md covers the format.
- For a mood over the whole edit (or a section), add an adjustment layer: a timeline
  overlay of `type` `adjust` with a look, mixed back at `amt`. Keep `amt` partial
  (around 0.5) so no shot is pushed hard. `compare_reference` `look: true` gives the
  render's tone, saturation and cast against the reference, the numbers to aim it at.

### 17. Colour invert

- Single negative frames punctuate cuts: 677, 1503, 1514 and 1568, and ten more in the
  podcast and basketball sections. A whole scene runs inverted, with black type over it
  (1557–1567). Inversion also applies to single elements: a texture, a word or a glow.
- Words can be windows (1558–1568). The frame is inverted in one colour, and the letters
  show the real picture duotoned in another colour, at the word's opacity.
- **Measure:** a frame that correlates with the negative of its neighbours, and not with
  the neighbours themselves.
- **OpenKatana:** the studio `invert` effect (with `amt`) and the `flash` transition with
  `mode: invert`. A word window is built in a project hook:
  - mask the duotoned frame to the glyphs;
  - draw the mask over the inverted frame.

  A built-in word window is a gap.

### 18. Opacity

- Every element has its own opacity, and it changes per scene:
  - A ghosted word goes 25% → 50% → 100% over three frames (659–662).
  - A word fades in 35% → 75% → 100% (219–221).
  - A giant word sits behind the subject at about 70% (1538–1555).
  - A word fades 100% → 0% while blurring 0 → 14 px (568–575).
  - Red letters sit at about 60–75% over the footage (640–642).
  - Textures and glows run at partial strength.
- **OpenKatana:** text `opacity_keys` and `letter_opacity_keys`, the `amt` of every
  studio effect, and composition `opacity`.

### 19. Letterbox

- Bars ease in over 16 frames to 133 px, hold, then retract over 6 frames.
- The letterbox can be a mode. In the finale it eases in while a mode switch flips
  (1643–1669) and settles at 232 px. It opens to 134 px for one wide shot
  (1709–1721) and closes again (1747–1763). At the end it closes to a 228 px strip
  over 18 frames before the end card (1801–1818).
- **OpenKatana:** an animated bars layer, keyed per frame.

## Text and graphics

### 20. Word slams

- Heavy, extended italic type (about 0.21 slant), with a chrome or white fill. Words
  slam in from 1.15–1.18× scale over 2 frames. Stacks of three lines sit at measured
  heights, with cap height about 0.185–0.2 of the frame.

### 21. Turbulent displacement

- An imperfection that bends type and effects:
  - A placeholder line goes wavy (402–404).
  - A word sits in rippling liquid (626–633).
  - Words stretch and warp (1520–1535).
  - Letters ripple at the edges (1557–1567).
  - Logo ornaments burn (160–166).
- **For type:** slide rows sideways and columns up and down by a sum of three sine
  waves, with phases that change every frame. Use 3–22 px at 1080 and a wave size of
  0.25–0.8 of the cap height.
- **OpenKatana:** `local_turbulent_displace`, a turbulent displace for
  plates, graphics and type (TIMELINE.md):
  - `displacement` turbulent, bulge or twist (each also `_smoother`), horizontal,
    vertical or cross; `amount` in px at 1080, `size`, `complexity` (octaves, 1-10) and
    `evolution` with `speed`. Amount, size, complexity, evolution and offset take
    keyframes with eases (`ease` is Easy Ease, `hold`, or a cubic-bezier), e.g.
    `[[0, 0, "ease"], [.25, 70], [1, 10]]` for a burst on a hit.
  - A seamless loop: `cycle` 1 with `speed` 0.5 repeats every 2 s (Cycle Evolution).
  - Big moves: a `_smoother` mode and `quality` `"high"` (antialiased); `pin`
    `"all_locked"` keeps the frame edges and never pulls pixels from beyond them.
  - A wavy line: `horizontal` or `vertical`, 3-22 px, `size` about the cap height.
  - A word in rippling liquid: `region` around the word with a `feather`, `speed` 1-2.
  - A boiling, hand-drawn edge: `complexity` 3-4, small `size`, `every` 2-3.
  - Burning ornaments: `twist` with a `drift` upwards.
  A project hook can still displace single glyphs. The `liquid` transition (`wobble`)
  and `lens_warp` cover a cut or a lens.
- **Displacement by real footage:** `local_displacement_map` bends the picture by
  another clip's channels (a displacement map): a heat-haze, glass, water
  or ripple plate as the map, `x`/`y` channels (luma for a grey plate), `amount` in px
  at 1080 (`amount_x`/`amount_y` per axis) and `smooth` to soften a noisy map. `fit`
  stretches, centres or tiles the map; `edges` `"wrap"` is Wrap Pixels Around. For a
  plate shot on black (static, dust), set `neutral` to `"mean"` so it scatters pixels
  instead of shifting the picture.

- **OpenKatana Distort pack:** Distort pack (openkatana/web/fx_distort.js, openkatana/fx_distort.py). Each effect is a coordinate map over util.remap, so `edges` (reflect/clamp/wrap) and `quality` ('high' = 4 sub-pixel samples) work everywhere, and `region` [x0, y0, x1, y1] with `feather` confines the move. Recipes:
  - Beat drop: {"local_shockwave": {"at": 2.0, "d": 0.5, "amount": 60, "width": 120, "split": 8}} on the shot that holds the drop.
  - Underwater or heat haze: {"local_wave_warp": {"wave_type": "smooth_noise", "wave_height": 6, "wave_width": 220, "direction": 90, "wave_speed": 0.4, "pinning": "all"}}.
  - Stone in a pond: {"local_ripple": {"center": [0.5, 0.6], "amplitude": [[0, 0], [0.3, 18], [2, 0]], "wavelength": 50, "conversion": "symmetric"}}.
  - Portal or whirl-in transition: {"local_twirl": {"angle": [[0, 0], [0.6, 540, "inout3"]], "radius": 0.6}}.
  - Fish-eye punch or pinch: {"local_bulge": {"height": [[0, 0], [0.15, 1.5, "out3"], [0.5, 0]], "horizontal_radius": 500, "vertical_radius": 500}}. Use a negative height to pinch; strong heights render at high quality automatically.
  - Tiny planet: {"local_polar": {"interpolation": 1}} on a wide landscape shot.
  - Kaleidoscope loop: {"local_kaleidoscope": {"segments": 8, "rotation": [[0, 0], [8, 360]], "size": 400}}. Prefer even segment counts with mirroring on; odd counts leave one seam.
  - Symmetry shot: {"local_mirror": {"reflection_center": [0.5, 0.5], "reflection_angle": 0}} (left onto right).
    Every main amount takes eased keyframes [[seconds, value, ease?], ...], and centres take [[seconds, [x, y]], ...].

### 22. Slash cuts, glitch slices and smears on type

- A word is cut by thin dark slash lines, with the pieces offset (223–234). On some
  frames it is smeared sideways by 8–46 px; on others it gets band glitches.

### 23. 3D camera-tracked text

- Words are anchored to a ground plane, moving with the camera and hidden behind
  foreground objects (1013–1098).
- **OpenKatana:** tracking plus `scene3d` text; needs verification.

### 24. Typing, ghosting and split colour

- Type-on at measured rates (2 characters per frame), ghost letters before a word lands,
  and a word changing colour from left to right.

- **OpenKatana Stylize pack:** Stylize effects plus the RGB split (`local_rgb_split`, `local_motion_tile`, `local_find_edges`, `local_emboss`, `local_mosaic`, `local_scatter`). These go in a shot's `fx` (or `layers`, or `post`); `true` uses the defaults, each one starts at `at`, and `region`/`feather` limit it to part of the frame.
      - Impact chromatic aberration on a hit: `{"local_rgb_split": {"amount": [[0, 0], [0.05, 40, "out3"], [0.4, 0]], "angle": 0}}`. Use `"mode": "radial", "quality": "high"` for a lens-edge fringe that grows towards the corners (quality only affects radial mode).
      - Kaleidoscopic wallpaper or a sliding brick wall: `{"local_motion_tile": {"tile_width": 33.3, "tile_height": 33.3, "mirror_edges": true, "phase": [[0, 0], [2, 360]]}}`. Keyframe `tile_center` (for example from [.5, .5] to [1.5, .5]) to scroll the tiles endlessly.
      - Pencil sketch or neon outline: `{"local_find_edges": true}` for dark lines on white, `{"local_find_edges": {"invert": true}}` for bright lines on black, or `"blend_with_original": 0.6` to keep the picture underneath.
      - Metal-stamp relief: `{"local_emboss": {"direction": 135, "relief": 3, "contrast": 200}}`.
      - Pixelate reveal or censor box: `{"local_mosaic": {"horizontal_blocks": [[0, 8], [0.6, 192, "in2"]], "vertical_blocks": [[0, 5], [0.6, 108, "in2"]]}}`. For a face blur, use `"region": [x0, y0, x1, y1]` with 12 x 12 blocks.
      - Sand or frosted-glass dissolve: `{"local_scatter": {"scatter_amount": [[0, 0], [0.5, 80]], "randomize_every_frame": true}}`. `"grain": "horizontal"` gives a VHS-like smear that keeps horizontal lines.
      - Cost at 1080p: each effect is well under 1.5 s per frame, including radial high quality, boiling scatter and tiles far larger than the frame.

## Interface scenes

### 25. Real interface, built for zooms

- Use the real interface, captured or rebuilt from its HTML and CSS. Keep it
  vector-sharp, because the camera zooms 4–5× into the composer. Match:
  - glow placement
  - the cursor and typing
  - attachment cards
  - the burst on send
  - 3D card motion

## What each version missed

The rebuild went through sixteen renders. These are the misses, in order:

- **v1:** built from thumbnails and 2 fps tiles, so it read as a different video.
  Missing: fast-edit motion, textures, lights and transitions.
- **v3** (the frame-accurate rebuild), missing:
  - VHS/CRT texture
  - 1970s soft-focus sepia
  - cel shading
  - 3D tracked text
  - a scanline glitch over a close-up
  - heavy environmental motion blur
  - particles and speed lines
  - shakes and blurs
- **v4–v7:** shake was measured with whole-frame correlation, so word stacks and moving
  subjects were added as fake shake. Blur was tied to every shake, and environmental
  blur spread to shots where the reference is sharp.
- **v8–v10:** camera-only shake, blur only on soft beats, and slash type. Still missing:
  - turbulent displacement
  - glow and deep glow, with the right placement
  - 3D camera and object blur
  - opacity per element
  - colour invert
  - textures
  - grain and grading
  - flicker
- **v11–v13:** the real interface, the anime finale, stock inserts, textures, type
  displacement and flicker transfer are in. Mistakes found and fixed on the way:
  - Single negative frames came out dark. A negative is light only when its source
    frame is dark, so grade bright frames down before inverting them.
  - The switch was drawn upright with a smooth glow. The reference's is slanted, its
    mark glows, and its lime glow burns with a ragged edge.
  - A cheetah beat was missed because it sat inside a long shot; check every cut, not
    only the shot list.
- **v14:** the user's v13 review. Fixed in v14:
  - The cut ran on the reference's own soundtrack, with its unrelated words (LOSER, LOVE
    MY KIDS) on screen. v14 runs on its own soundtrack, and every word follows its voice
    lines.
  - The cold open, switch and punch burst stayed on the losing sumo. v14 aura-farms the
    grandpa, the winner.
  - The interface pages were blurred by a 1.3 px look over the whole page. The page's own
    frames were sharp. Never put a blur look on vector UI; motion blur belongs on the
    whips only.
  - The finale had too little fighting. v14 cuts a real fight (CC BY anime) shot for shot
    on a 26-hit fight track in the soundtrack.
- **v15:** the user's v14 review: "stop trying to copy everything 1 to 1". Each scene is now
  built for what it has to say. Fixed in v15:
  - The order now serves attention and story. The strongest scene opens as the hook,
    then how it is made, then the results; the grandpa's win closes on the brand.
  - Cuts land on the music's beats, one shot per beat while tension builds, not at the
    reference's frame numbers. The cut that was "too fast and not synced" was the
    reference timing laid over different music.
  - The win must be on screen. Show both people as the loser goes down, not a crash zoom
    on the winner alone.
  - Words as windows (reference 1558–1568, BOWLING): the frame is inverted in one colour,
    and the letters show the real picture duotoned in another, at the word's opacity.
    Shown words can also sit at low opacity so the shot reads through them.
  - Motion-design tools used: eased keyframes on every animated value; eased camera
    zooms, crashes and pulses on beats; speed ramps; optical-flow slow motion (rendered
    plates, not frame blending); two-shot whip, zoom-through, light-leak and flash
    transitions; deep glow, light leak and film weave on the aura shots; speed lines and
    frame slices.
  - Generated voice lines added nothing. Words on screen carry the story; the music and
    real effects carry the energy.
- **v16:** the user's v15 review:
  - **Keep the story order.** The cold open (the hero's win) opens and the finale closes.
    The hook is the cold open itself.
  - **Fewer words.** Keep only the words that land a beat (TOO OLD?, SPEED, GO, AURA).
    Every extra word dilutes them.
  - **Never stretch or repeat footage to fill time.** Use each take once, at its own speed.
    Cut a scene to the length its footage has.
  - **One brand colour everywhere.** The product's accent (OpenKatana red) is on every
    switch, badge and mark, including inside screen recordings of other apps.
  - **A switch glows only once it is on.** A glow while OFF reads as already on.
  - **A badge shares its label's tilt.** Use the label's own rotation and italic skew, so
    they read as one object.
  - **Real footage over drawn graphics.** A real speedometer clip beats a drawn gauge.

## Status in the launch cut (v15)

v15 adds to the table below:
- **Opacity:** low-opacity words.
- **Colour invert:** the word-window treatment.
- **Motion blur and whips:** eased camera moves and two-shot transitions.
- **Cut rhythm:** optical-flow slow motion and speed ramps.

| # | Effect | Status |
|---|---|---|
| 1 | Cut rhythm and time remapping | Done: every section is retimed onto the soundtrack through the shared map; the finale cuts on its fight track |
| 2 | Camera shake | Done; logo section at half strength to keep the switch size. Finale jolts are placed on the fight track's hits, not measured |
| 3 | Motion blur, whips, smears | Done |
| 4 | 3D camera and object blur | Partial: interface cards and the link pill move in 3D with blur; footage moves in 2D |
| 5 | Crash zooms | Done |
| 6 | Environmental motion blur | Done |
| 7 | Exposure flashes | Done |
| 8 | Glow and deep glow | Done for the switches and the interface; other elements not measured |
| 9 | Flicker | Done: transferred per frame from the reference |
| 10 | Flares and light leaks | Done: flares plus texture leaks and burns on the flashes |
| 11 | Grain and noise | Done per section |
| 12 | Texture overlays | Done: film dust and scratches, lens dirt, leaks, halftone, grunge, paper and marble in letters, sparks, embers, fire, smoke |
| 13 | VHS/CRT and scanlines | Section not in the cut |
| 14 | 1970s sepia | Section not in the cut |
| 15 | Particles, speed lines, cel shading | Done in the finale: stylised CC BY anime footage ("Koji") with its own speed streaks and ink impact frames, texture particles |
| 16 | Grading per shot | Done in the finale and on stock inserts; other sections are graded per section |
| 17 | Colour invert | Done, including the finale's red, blue and teal negatives |
| 18 | Opacity | Partial: text, textures and glows have their own opacity; not audited per scene |
| 19 | Letterbox | Done, including the finale's mode letterbox |
| 20 | Word slams | Done |
| 21 | Turbulent displacement | Done for type; plates and graphics now have the built-in `local_turbulent_displace` |
| 22 | Slash cuts, glitches, smears | Done |
| 23 | 3D tracked text | Section not in the cut |
| 24 | Typing, ghosting, split colour | Done |
| 25 | Real interface | Done: the chat and album scenes run on the captured Claude page, shown sharp |

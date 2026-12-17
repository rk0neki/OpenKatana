# Rendering speed and output

A timeline render draws each frame in a headless browser, encodes it as PNG and hands it to FFmpeg. By default one
browser draws every frame in order, each frame is kept as a PNG in the job's `render/frames/` folder, and FFmpeg encodes
them with libx264. Four options make long or large renders faster and lighter. None of them changes the timeline, and
the receipt's `render_settings` records what a render used.

| Option | Values | What it does |
| --- | --- | --- |
| `workers` | 1 (default) .. 32, or `auto` | Several browsers draw frames at once; frame *k* goes to worker *k* mod *n* and frames reach the encoder in order. The frames and the video are byte-for-byte the same for any count (hook scripts are the one caveat, below). `auto` uses half the CPU threads, at most 4, and 1 for a timeline with hooks. |
| `stream` | false (default), true | Pipe each PNG straight into FFmpeg instead of writing `render/frames/`. Same frames and video; only the finished files are written. |
| `encoder` | `libx264` (default), `auto` or one of the encoders below | Encode on a graphics card or with another codec. `auto` takes the first H.264 hardware encoder that works, in the order NVENC, Quick Sync, AMF, VideoToolbox. Each render first test-encodes at the canvas size; an encoder that does not work there (no such GPU or driver, an FFmpeg built without it, or a canvas under about 145 px wide for NVENC) falls back to libx264, with the reason in `encoder_note` (and an `encoder_fallback` warning when the encoder was named rather than `auto`). If it passes the test and then fails on the real frames (for example when the GPU has no encode session free), PNG frames on disk are encoded again with libx264 and the note says so; streamed frames were not kept, so a streamed render fails instead and asks for libx264 or `stream` off. |
| `gpu` | false (default), true | Let the browser rasterize on the graphics card. The receipt's `gpu_renderer` names the device it used. |

Page renders (`render_page`) and compositions (`render_composition`) take `workers` too, from 1 to 16. Each extra
browser first redraws one of the determinism samples and must match it, and the frames are byte for byte those of one
browser ([COMPOSITIONS](COMPOSITIONS.md), [EDITOR_TOOLS](EDITOR_TOOLS.md)). They have no streaming or GPU option, and
neither do 3D scenes or HDR finishing.

Every encoder is set for constant quality with no bitrate cap, and every one goes through the same BT.709 colour
conversion and tags as libx264. Whether an encoder exists depends on the machine and on how FFmpeg was built.

| Encoder | Codec | Runs on | Tested here |
| --- | --- | --- | --- |
| `libx264` | H.264 | CPU | yes (the default and the fallback) |
| `h264_nvenc`, `hevc_nvenc` | H.264, HEVC | NVIDIA GPU | yes (RTX 3060 Laptop GPU) |
| `av1_nvenc` | AV1 | NVIDIA GPU, RTX 40 series or newer | no: this RTX 3060 has no AV1 encoder, so here it falls back to libx264 |
| `h264_qsv`, `hevc_qsv` | H.264, HEVC | Intel Quick Sync | yes (Intel integrated graphics, Windows) |
| `av1_qsv` | AV1 | Intel Quick Sync, Arc or newer | no: unsupported by this machine's Intel graphics |
| `h264_amf`, `hevc_amf` | H.264, HEVC | AMD GPU | no AMD GPU here |
| `h264_videotoolbox`, `hevc_videotoolbox` | H.264, HEVC | macOS | not tested (no Mac) |
| `libsvtav1` | AV1 | CPU (SVT-AV1) | yes |

Untested means the settings were written from FFmpeg's documentation and never ran: the per-render test encode
catches an encoder that is missing, but not one whose quality settings are poorly chosen. Studio marks these encoders
"(untested)".

Pass them to `start_render` (MCP or `openkatana call`), to `openkatana render` as `--workers`, `--stream`, `--gpu` and
`--encoder`, in Studio under Render & review → Render settings, or in the JSON body of Studio's `/api/render`. There, an option left out comes from the environment, then
the default. Python code that calls `openkatana.render.render()` directly gets the defaults and is not affected by
these variables. Hosted renders always use one worker, PNG files, the CPU and libx264; more browsers were not tested
inside the worker container's limits (4 CPUs, 6 GB).

A render job records the options it was started with, filled in from the environment and the defaults. Starting it
again with the same request ID returns that job without reading the environment again; an option given that differs
from the recorded one is refused, so use a new request ID for a different setting. An unknown option, or an on/off
variable set to anything but `1`/`true`/`yes`/`on` or `0`/`false`/`no`/`off`, is refused before anything starts.

| Variable | Example |
| --- | --- |
| `OPENKATANA_RENDER_WORKERS` | `auto` or `4` |
| `OPENKATANA_RENDER_STREAM` | `1` or `0` |
| `OPENKATANA_RENDER_GPU` | `1` or `0` |
| `OPENKATANA_ENCODER` | `auto` |

```sh
openkatana render timeline.json --out work/render --workers auto --stream --encoder auto
```

## Delivery masters

`master` also writes `master.mov` beside `video.mp4`, for a finishing or broadcast hand-off. FFmpeg encodes both files in
the same run from the same frames, with or without `stream`. Browsers cannot play these codecs, so `video.mp4` stays the
review copy: Studio plays it, and the render QA checks read it.

| `master` | Codec | Picture | Sound |
| --- | --- | --- | --- |
| `prores_hq` | Apple ProRes 422 HQ (`prores_ks`) | 4:2:2 10-bit | 24-bit PCM, 48 kHz |
| `prores_422` | Apple ProRes 422 | 4:2:2 10-bit | 24-bit PCM, 48 kHz |
| `dnxhr_hq` | Avid DNxHR HQ (`dnxhd`) | 4:2:2 8-bit | 24-bit PCM, 48 kHz |
| `dnxhr_hqx` | Avid DNxHR HQX | 4:2:2 10-bit | 24-bit PCM, 48 kHz |

- **Colour and sound.** Both files go through the same BT.709 limited-range conversion and carry the same tags. A
  mixed soundtrack is written from the mix. A copied soundtrack is decoded to PCM; `video.mp4` keeps its original
  packets.
- **What gets checked.** The receipt's `master` entry gives the master's codec, profile, pixel format, frame count,
  colour tags, sound, size and SHA-256. A master with the wrong frame count, pixel format or tags, or with no PCM sound,
  fails the render's contract.
- **What gets refused.** A master this FFmpeg cannot encode is refused when the render is requested, as is DNxHR on a
  canvas smaller than 256x120, which FFmpeg's encoder needs. Neither falls back to another format.
- **No 4444 profiles.** The engine draws opaque frames, so there is no alpha channel to carry.

Pass `master` to `start_render` or `render_batch`, to `openkatana render --master`, or choose it in Studio under Render
settings → Delivery master. Hosted renders write no master. The tests render all four formats, ProRes 422 HQ from
frames on disk with a mix, and DNxHR HQ streamed at 9:16 with a copied soundtrack. They read each file's luma plane
back: ProRes frames match BT.709 to within a fraction of a 10-bit code value. Whether an editing application accepts the
files was not tested.

## When to use them

- **Long or 1080p+ renders:** `workers` and `stream`. Each worker is one more browser process with its own canvases, so
  memory grows with the count.
- **Keep `stream` off when something reads the frames:** `preview_effect` and the ComfyUI *OpenKatana · Render to video* node ask for
  PNG frames themselves; a job you want to inspect frame by frame needs them too. `get_render` reports
  `rendered_frames` in both modes.
- **`encoder`** moves the encode off the CPU or changes the codec. With `stream` the encode already overlaps the
  drawing, so it gained little in the measurements below. The NVENC files were 1.5 to 2.6 times larger than libx264's
  and Quick Sync's about 1.2 times; SVT-AV1's were half the size at the same speed. Hardware encoder output also
  differs between GPUs and drivers. Some players and editors cannot open AV1 or HEVC; H.264 plays everywhere.
- **`gpu`** is off by default on purpose. Most effects are per-pixel JavaScript that runs on the CPU whichever way the
  canvas is rasterized, so it rarely speeds a timeline up, and GPU antialiasing differs slightly from the CPU's, so frames
  are no longer identical between machines.
- **Hook scripts** run in every worker's browser. A hook that keeps state from one frame to the next (rather than
  computing each frame from its arguments) draws differently when frames are split; `auto` therefore keeps one worker for
  a timeline with hooks, and an explicit count above 1 adds a `parallel_hooks` warning.

## Measured

A 240-frame 1080x1920, 60 fps timeline built from the quick-edit media (three shots with Twirl, Deep Glow and Echo, plus
a title), rendered end to end including the encode, on a Windows 11 laptop with 16 CPU threads and an RTX 3060 Laptop
GPU. Two runs of the same setting differed by up to about 10%. This first table was measured with the 0.1.3 engine;
the engine changes below come after it.

| Render | Time | Frames per second | Written to disk | Compared with the default render |
| --- | --- | --- | --- | --- |
| Default: 1 worker, PNG files, libx264 | 65 s | 3.7 | 716 MB of PNGs + video | |
| `workers=4` | 30 s | 7.9 | 716 MB of PNGs + video | same frames, same video |
| `workers=4, stream` | 28-30 s | 8.1-8.6 | 3.5 MB (video only) | same frames, same video |
| `workers=6, stream` | 26 s | 9.2 | 3.5 MB | same frames, same video |
| `workers=8, stream` | 33 s | 7.3 | 3.5 MB | same frames, same video |
| `workers=4, stream, encoder=h264_nvenc` | 28 s | 8.7 | 9.0 MB | same frames, NVENC video |
| `workers=4, stream, encoder=hevc_nvenc` | 29 s | 8.2 | 5.4 MB | same frames, NVENC video |
| `workers=4, stream, gpu` | 30 s | 8.1 | 3.5 MB | 72 of 240 frames identical |

Here 4 to 6 workers paid off and 8 was slower than 4: past that point the browsers compete for the same cores. Each PNG
frame was about 3 MB at this size, so a 1,873-frame video keeps roughly 5.6 GB of frames on disk without `stream`.

To check that splitting frames changes no pixel, two timelines were rendered with 1 worker, with 3 workers, and by
one browser in reverse frame order. The first had all 37 effects of the effects reel, 16 transition types and graffiti
text (370 frames); the second had flash transitions, camera shake, all five specials, texture and adjustment overlays
and stickers (96 frames). Every frame was byte-identical in every run. Hook scripts were not part of this check.

## Engine speed

Two engine changes make time effects cheaper without changing any pixel:

- **Nested renders kept across frames.** Echo, Frame Blend, Posterize Time and Time Displacement draw their shot at other
  frames. A nested render whose part of the shot has no time effect of its own depends only on the shot, the frame, how
  far down the effect stack it goes and whether a transition is drawing it, so it is now kept for the following frames
  (least recently used out first, at most 192 MB of pixels per browser). Consecutive frames of an echo reuse each other's
  echoes instead of drawing them again. A nested render that itself contains a time effect is still kept for its own
  frame only. Timelines with hook scripts are not cached across frames, because a hook may keep state between calls. `window.OPENKATANA_NO_FRAME_CACHE = true` in the render page turns the cross-frame cache off; a test
  renders stacked time effects both ways and compares every frame.
- **Echo's per-pixel loops** skip the alpha channel (the result is opaque) and reuse one accumulation buffer.

Studio's preview now draws frames without encoding a PNG (`OpenKatana.draw`), which saves about 60 ms a frame at
1080x1920 while scrubbing or playing.

The benchmark timeline above, measured again after these changes with `scripts/render_bench.py`, one run each:

| Render | Time | Frames per second | Video | Compared with the 0.1.3 default render |
| --- | --- | --- | --- | --- |
| Default: 1 worker, PNG files, libx264 | 57.9 s (was 65 s) | 4.1 | 3.4 MB | all 240 frames identical |
| `workers=4, stream` | 23.1 s (was 28-30 s) | 10.4 | 3.4 MB | all 240 frames identical |
| `workers=4, stream, encoder=h264_qsv` | 27.9 s | 8.6 | 4.0 MB | all 240 frames identical |
| `workers=4, stream, encoder=libsvtav1` | 22.8 s | 10.5 | 1.7 MB | all 240 frames identical |

On the Echo shot alone (80 frames, one browser), drawing went from 305 ms to 210 ms a frame.

Measured and not adopted:

- **Raw RGBA instead of PNG.** Reading the canvas as raw pixels costs almost nothing, but getting 8.3 MB a frame out
  of the page did not beat the PNG: a POST to the render page's server took 587 ms a frame and a same-origin WebSocket
  135 ms, against 102 to 106 ms for the PNG encode and transfer. The PNG path stays.
- **Caching text shadows.** Four lines of 30 glowing letters at 140 px added about 1 ms a frame, too little to justify
  drawing text differently.

### Measuring on your machine

```sh
python scripts/render_bench.py PROJECT_FOLDER --out work/bench --config workers=1 --config workers=4,stream=1 --config workers=4,stream=1,encoder=auto
```

Each `--config` renders the project's saved timeline once into its own folder under `--out` and reports the settings
used, the encoder that ran, the time, frames a second, the video size and how many frames match the first
configuration. The `OPENKATANA_RENDER_*` variables are not read, so each configuration is exactly what it says.

## Render queue

By default every render job starts at once. A job started with `max_parallel` (1 to 32) joins a queue instead: it
waits, with state `queued` and its `queue_position`, until fewer than that many queued jobs are rendering, then
renders. `priority` (-100 to 100, default 0) goes first; equal priorities go in the order they were started.
`OPENKATANA_MAX_RENDERS` gives every job a `max_parallel` when none is passed. Studio sets both under Render
settings (Queue, Priority in the queue).

The queue is the folder `.openkatana/queue` in the project. Set `OPENKATANA_QUEUE_DIR` to one folder for several
projects to share one limit on this computer. A rendering job holds an operating-system lock on a slot file, so a
crashed worker frees its slot at once, and the ticket of a worker that is gone is removed by the next job that looks.
### Memory budget

`max_memory_gb` (0.5 to 4096), or `OPENKATANA_RENDER_MEMORY_GB`, also queues a job, with up to 32 at once unless
`max_parallel` says fewer.

- **When a job starts.** It starts only when its estimated peak memory, plus the estimates of the jobs rendering from
  the same queue folder, fits in the budget. While it waits, `get_render` shows `queue_reason: "memory"`. A job never
  jumps ahead of an earlier ticket that is waiting for room.
- **No deadlock.** A job whose estimate alone exceeds the budget still starts when nothing else renders.
- **The estimate.** Recorded in the job's `queue.memory_gb` when it is submitted:
  `0.57 + 0.62 × MP + workers × (0.5 + 0.27 × MP)` GB, where MP is the canvas in megapixels.

The numbers were fitted to the peak private memory of the whole render (worker, Chrome browsers and FFmpeg), measured
on Windows 11 with Chrome by `scripts/measure_render_memory.py`:

| Canvas | Workers | Measured | Estimate |
| --- | --- | --- | --- |
| 1280x720, plates with glow and grade | 1 / 2 | 1.89 / 2.43 GB | 1.89 / 2.64 GB |
| 1920x1080, the same | 1 / 2 | 2.92 / 3.42 GB | 2.92 / 3.98 GB |
| 1080x1920, the benchmark timeline | 1 / 3 | 2.84 / 4.94 GB | 2.92 / 5.04 GB |

It is an estimate, not a measurement of the running job. Timelines with many layers, nested comps, large source
clips, a delivery master, another browser build or another operating system can use more. The budget decides what
starts; it does not stop a render that grows past it. GPU memory is not counted.

## Render QA

Every render receipt has a `qa` report, written by `openkatana/qa.py` after encoding. Its warnings also appear in the
receipt's `warnings`, marked `source: render_qa`. They are advice: they never change the render, and the strict
review gate does not block on them. Read the frames yourself before acting on one.

| Check | Warning | What is measured |
|---|---|---|
| General flashes | `flash_rate` | More than 3 flashes in any one second in the whole frame's average luminance. A flash is a pair of opposing changes of at least 10 % of maximum relative luminance, with the darker state below 0.8. |
| Localised flashes | `flash_local` | The same rule pixel by pixel. A region a third of the frame wide and high (WCAG's estimate of a 10-degree field) has a transition when a quarter of its pixels change the same way on one frame. Reported only when the whole-frame check did not already warn. |
| Red flashes | `red_flash` | Saturated red (R / (R + G + B) ≥ 0.8) whose (R − G − B) × 320 changes by more than 20, in the same regions. |
| Black and frozen runs | `black_frames`, `frozen_frames` | Average luma below 0.03 for 0.5 s; identical frames for 1 s. |
| Loudness | `loudness`, `true_peak` | Integrated loudness outside −16..−9 LUFS; true peak above −1 dBTP (FFmpeg ebur128). |
| A/V sync | `av_sync` | The audio stream starting more than a frame from the picture, ending more than a frame plus one AAC frame from it, or gaps between audio packets. Container level only: it does not judge lip sync inside the pictures. |
| Clipping | `audio_clipping` | Runs of 3 or more samples at 99.9 % of full scale, or samples past full scale. Measured in the mixed soundtrack before encoding when there is one, otherwise in the delivered audio. The audio is read in chunks. |
| Faces | `face_cropped` | A tracked face more than 25 % outside the frame. |
| Text | `text_safe_area`, `text_contrast`, `text_overlap`, `text_over_face` | Anchors outside the central 90 %. The engine also probes plain global text (not hook or graffiti text) every half second and at each item's middle frame. It records the pixels each item changed and what was behind them. Contrast is the larger of the 90th percentile per-pixel contrast against the backdrop and the item's own fill-against-stroke, box or shadow contrast, with the median across probes below 3:1 warned. Boxes drawn on the same frame that overlap by 10 % of the smaller one are warned, and so is text covering 15 % of a tracked face. |
| Decoding | `qa_incomplete` | FFmpeg did not decode every frame, or an audio check could not run. A partial check is never reported as a pass. |

The probes are in `frame-trace.json` under `text`, and they only read the canvas: probed frames are pixel for pixel
the same (`window.OPENKATANA_TEXT_PROBE = false` turns them off in a page). Pixels are averaged in a 160-pixel-wide
copy before linearising. Flashes in a region must line up on the same frame, and fine flickering patterns (the WCAG
pattern rule) are not checked.

`revise_motion` reads each attempt's render QA. A camera revision that brings a flash warning attempt 0 did not have
is never kept, however well it scores. Flash and text warnings of the kept attempt are listed for the editor, because
camera changes cannot fix them.

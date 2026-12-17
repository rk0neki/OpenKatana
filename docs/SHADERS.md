# Shader plugins

A shader plugin is a GLSL fragment shader plus a small manifest that declares its parameters. A project can use one in
two ways:

- as the `local_shader` effect, either a shot `fx` key, a `post` key or a layer;
- as a `shader` transition between two shots.

Plugins are files in the project, so nothing is installed and nothing is downloaded. The renderer draws them in WebGL2.
Without a GPU, Chromium runs WebGL on SwiftShader, a software renderer, so a CPU render gives the same pixels on every
run, like the rest of the engine.

## The manifest

`<name>.shader.json`, anywhere in the project:

```json
{
  "openkatana_shader": 1,
  "name": "duotone",
  "kind": "effect",
  "glsl": "duotone.frag",
  "description": "Maps luma between two colours.",
  "params": {
    "dark":   {"type": "color", "default": "#1a1040"},
    "light":  {"type": "color", "default": "#ffd27a"},
    "amount": {"type": "float", "min": 0, "max": 1, "default": 1},
    "center": {"type": "vec2",  "min": 0, "max": 1, "default": [0.5, 0.5]},
    "steps":  {"type": "int",   "min": 0, "max": 16, "default": 0},
    "flip":   {"type": "bool",  "default": false}
  }
}
```

| Field | Meaning |
| --- | --- |
| `kind` | `effect` or `transition`. A plugin of one kind cannot be used as the other. |
| `glsl` | The shader file (`.frag` or `.glsl`), relative to the manifest, inside the project. |
| `params` | Up to 32. Names are lowercase letters, digits and `_`, and may not be `type`, `src`, `mix`, `at`, `d`, `align`, `phase` or `order`. |

Parameter types:

| Type | Uniform | Range | Values in the timeline |
| --- | --- | --- | --- |
| `float` | `float p_<name>` | `min`/`max` required | A number, or keyframes `[[s, v], ...]` with eases as in other effects, or an audio binding (docs/EXPANSION.md). |
| `int` | `int p_<name>` | `min`/`max` required | The same as `float`, rounded. |
| `vec2` | `vec2 p_<name>` | `min`/`max` for each part | `[x, y]` or keyframes of `[x, y]`. |
| `color` | `vec3 p_<name>` | 0..1 per channel | A colour, as elsewhere in the timeline. |
| `bool` | `bool p_<name>` | | `true` or `false`. |

Each parameter needs a `default` inside its range. A value the timeline leaves out takes the default.

## The shader

The file is only the shader's body. OpenKatana writes everything above it:
- `#version 300 es` and `precision highp float`;
- the inputs below;
- one `p_<name>` uniform per parameter.

So a plugin may not contain `#version`, `#extension`, `#include` or `uniform` declarations; validation refuses them. It
must have `void main()` and write `fragColor`. Line numbers in compiler messages count from the top of your file.

| Input | Meaning |
| --- | --- |
| `in vec2 v_uv` | Position in the frame, 0..1. The origin is bottom-left, as in GLSL, so `v_uv.y` grows upwards. |
| `out vec4 fragColor` | The output colour (straight alpha). |
| `uniform vec2 u_resolution` | The frame size in pixels. |
| `uniform float u_time` | Seconds from the effect's `at` (effects) or from the start of the transition window. |
| `uniform int u_frame` | The output frame number. |
| `uniform sampler2D u_image` | Effects: the picture so far, at the point in the stack where the effect runs. |
| `uniform sampler2D u_from`, `u_to` | Transitions: the outgoing shot and the incoming one, each through its full pipeline. |
| `uniform float u_progress` | Transitions: 0..1 over the window, sampled at the middle of each frame. |

Textures use linear filtering and clamp at the edges.

```glsl
// duotone.frag
void main() {
  vec4 c = texture(u_image, v_uv);
  float y = dot(c.rgb, vec3(.2126, .7152, .0722));
  if (p_steps > 0) y = floor(y * float(p_steps)) / float(p_steps);
  if (p_flip) y = 1. - y;
  fragColor = vec4(mix(c.rgb, mix(p_dark, p_light, y), p_amount), c.a);
}
```

```glsl
// slide.frag, a transition
void main() {
  vec2 a = v_uv + vec2(u_progress, 0.), b = v_uv - vec2(1. - u_progress, 0.);
  fragColor = a.x < 1. ? texture(u_from, a) : texture(u_to, b);
}
```

## Using a plugin

```json
"fx": {"local_shader": {"src": "shaders/duotone.shader.json", "amount": [[0, 0], [0.5, 1, "ease"]], "light": "#9ef0ff"}}
```

- `src` is the manifest's project path.
- `mix` (default 1, keyframable) blends the shader's picture over the picture underneath.
- `at` starts the effect that many seconds into the shot.
- As a layer, `{"type": "local_shader", "src": ..., "phase": "over"}` places it anywhere in the stack, and a shot may
  carry several such layers. An `fx` object holds one `local_shader`.
- In the default stack the effect runs at order 69, just after the colour pack.

```json
"transition": {"type": "shader", "src": "shaders/slide.shader.json", "d": 0.4, "align": "center"}
```

A transition takes `d` (default 0.5 s), `align` and the plugin's own parameters, and follows the same window rules as
the built-in transitions.

## Checks and receipts

When a project is known (save, render, `validate_timeline`), every use is checked:
- the manifest's shape and the GLSL's forbidden directives;
- the kind;
- that each timeline field is one of the plugin's parameters;
- each value's type and range.

Unknown fields are refused, not ignored. Without a project only `src`, `mix` and `at` can be checked.

The shader is compiled when it is first drawn. A compile or link error stops the render and reports the plugin's path
and the compiler's message. The manifest and GLSL digests go into the render's `input-manifest.json`, like fonts and
LUTs. `preview_effect` copies a plugin into its preview folder, so `{"effect": "local_shader", "params": {"src": ...}}`
previews it on the test card or on project media.

## Limits

- A plugin is code that runs inside the render browser, like a project hook. It reads only the frames and values it is
  given and has no access to files, the network or page script.
- A shader that loops for a very long time can stall the render; OpenKatana adds no time limit of its own. Use plugins
  you have read.
- One pass per plugin. There are no extra textures, no buffers carried between frames and no access to other clips;
  chain several layers for multi-pass looks.
- With `gpu` renders the GPU draws shaders, so pixels may differ slightly between graphics cards and drivers, as for the
  rest of a GPU render (docs/RENDERING.md).

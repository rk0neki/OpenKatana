# Templates and batch renders

A template is a timeline with named slots. A table of rows fills it: one project and one render per row. Use it for
campaign variants, localised versions or lyric videos.

## The template

A template is a folder, or a `.oktemplate` file (a zip of that folder), holding:

- `template.json`:
  ```json
  {"openkatana_template": 1, "name": "Promo", "description": "A titled photo",
   "params": {
     "title":   {"type": "text", "max_length": 40},
     "photo":   {"type": "media", "kinds": ["image", "video"], "default": "backdrop.png"},
     "seconds": {"type": "number", "min": 1, "max": 10, "default": 4},
     "accent":  {"type": "color", "default": "#ff3366"},
     "tone":    {"type": "choice", "options": ["bw", "clean"], "default": "clean"}},
   "timeline": {"canvas": {"w": 1080, "h": 1920, "fps": 30, "frames": 120},
                "fonts": [{"family": "Title", "url": "fonts/Title.ttf"}],
                "clips": {"hero": "{{photo.clip}}"}, "look": "{{tone}}",
                "shots": [{"clip": "hero", "t0": 0, "t1": "{{seconds}}"}],
                "text": [{"type": "font", "family": "Title", "text": "Hi {{title}}!", "f0": 0, "f1": 120,
                          "fill": "{{accent}}", "pos": [0.5, 0.8], "size": 90}]}}
  ```
- `files/` (optional): fonts, logos and other fixed media. They are copied into each project at the same relative
  path, so `files/fonts/Title.ttf` is `fonts/Title.ttf` to the timeline.

### Param types

| Type | Fields |
|---|---|
| `text` | `default`, `max_length` (200) |
| `number` | `default`, `min`, `max`, `integer` |
| `bool` | `default` |
| `color` | `default` |
| `choice` | `options`, `default` |
| `media` | `kinds` (`image`, `video`, `audio`; all by default), `default` (a file in `files/`) |

A param without a `default` is required.

### Slots

- A string that is exactly `"{{name}}"` becomes the value with its type, so a number stays a number.
- Inside longer text, `{{name}}` is replaced by the value as text.
- A media value is imported into the project, and its slot names which part of it to use:
  - `"{{photo.clip}}"` is its clip, for `clips`.
  - `"{{photo}}"` or `"{{photo.path}}"` is its project path, for an audio `src`.
  - `"{{photo.id}}"` is its asset id, for native `asset_id`.
- Keys are never templated.
- A slot that names no param is refused. A param that no slot uses is reported by `check_template` as unused.

## Rows

Rows come from one of:
- a JSON list of objects;
- a `.json` file;
- a `.csv` file with a header row.

Each column is a param, plus an optional `id`. The `id` names the project, `<project_prefix>-<id>`; rows without one
are numbered from 1.

- CSV values are converted to each param's type (`true`/`yes`/`1` for bool). An empty cell takes the default.
- A media value is a file path; a relative path is read from the rows file's folder.
- A column that is not a param is refused.

## Tools

- `check_template(template, rows?, rows_file?, pack_to?)` checks:
  - the template's params, slots and files;
  - with rows, every row's values and media files.

  `pack_to` writes a template folder as a `.oktemplate` file. Templates are never overwritten.
- `render_batch(template, project_prefix, request_id, rows | rows_file, max_parallel=1, priority=0, workers?, encoder?)`
  makes each row's project:
  1. copies the template files;
  2. imports the row's media as `review_pending`;
  3. fills and saves the timeline, which is validated like any save;
  4. queues the render.

  All the batch's renders share one queue (`.openkatana-queue` in the workspace), so at most `max_parallel` run at once,
  in `priority` order (see [Rendering](RENDERING.md#render-queue)). Each result names its `project_id` and `job_id` for
  `get_render`.

### Reruns

- Running again with the same `request_id` and rows returns the same projects and jobs; nothing is rendered twice.
- A project that already exists but was made from other values is refused. Use another `project_prefix`.
- A row that fails (a missing file, an invalid timeline) leaves no half-made project behind. The rows before it keep
  their projects and jobs, so fixing the row and rerunning the same request continues from there.

## Limits

- Templates and batches run on a local install. The hosted pilot refuses both tools.
- A batch makes ordinary projects: review gates, strict review mode and receipts apply to each one as usual.
- Up to 500 rows per call, and templates up to 2,000 files and 2 GB.

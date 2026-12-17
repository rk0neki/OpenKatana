"""Time renders of one timeline with different render settings and check that their frames match.

    python scripts/render_bench.py PROJECT_OR_TIMELINE --out DIR [--config workers=1] [--config workers=4,stream=1] ...

Each --config is a comma-separated list of render options (workers=N|auto, stream=0|1, gpu=0|1, encoder=NAME). Without
--config the bench runs 1 worker, 'auto' workers, and 'auto' workers with streaming. Every configuration renders into
its own new folder under --out, and the report (DIR/bench.json, also printed) gives for each: the settings used, the
encoder that ran, wall time, frames a second, the video's size, and how many frames are identical to the first
configuration's (by PNG hash; GPU drawing may differ). The environment's OPENKATANA_RENDER_* settings are not read:
each configuration is exactly what it says. Run it on a quiet machine and repeat it; one run is one sample.
"""
import argparse
import json
import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from openkatana.render import render, render_options, write_json  # noqa: E402

DEFAULT_CONFIGS = ['workers=1', 'workers=auto', 'workers=auto,stream=1']


def parse_config(text: str) -> dict:
    """'workers=4,stream=1' -> {'workers': 4, 'stream': True}, validated like any render option."""
    options = {}
    for part in filter(None, (p.strip() for p in text.split(','))):
        name, sep, value = part.partition('=')
        if not sep:
            raise SystemExit(f'--config {text!r}: write each option as name=value')
        name, value = name.strip(), value.strip()
        if name in ('stream', 'gpu'):
            if value not in ('0', '1'):
                raise SystemExit(f'--config {text!r}: {name} takes 0 or 1')
            options[name] = value == '1'
        elif name == 'workers':
            options[name] = value if value == 'auto' else int(value) if value.isdigit() else value
        elif name == 'encoder':
            options[name] = value
        else:
            raise SystemExit(f'--config {text!r}: unknown option {name!r} (workers, stream, gpu, encoder)')
    render_options(**options)   # refuse a bad value before rendering anything
    return options


def main(argv=None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('timeline', type=Path, help='a project folder (its timeline.json) or a timeline JSON file')
    parser.add_argument('--out', type=Path, required=True, help='a new or empty folder for the renders and bench.json')
    parser.add_argument('--config', action='append', help='render options for one run, e.g. workers=4,stream=1')
    args = parser.parse_args(argv)
    timeline = args.timeline / 'timeline.json' if args.timeline.is_dir() else args.timeline
    if not timeline.is_file():
        raise SystemExit(f'No timeline at {timeline}')
    if args.out.exists() and any(args.out.iterdir()):
        raise SystemExit(f'{args.out} is not empty; give a new folder')
    configs = [(text, parse_config(text)) for text in (args.config or DEFAULT_CONFIGS)]
    args.out.mkdir(parents=True, exist_ok=True)
    runs, first = [], None
    for index, (text, options) in enumerate(configs):
        target = args.out / f'{index:02d}'
        start = time.perf_counter()
        receipt = render(timeline, target, **options)
        seconds = time.perf_counter() - start
        hashes = receipt['frame_hashes']
        first = first or hashes
        runs.append({'config': text, 'settings': receipt['render_settings'], 'seconds': round(seconds, 2),
                     'fps': round(receipt['frames'] / seconds, 2), 'video_bytes': (target / 'video.mp4').stat().st_size,
                     'frames': receipt['frames'], 'identical_to_first': sum(hashes.get(k) == v for k, v in first.items()),
                     'folder': target.name})
        print(f"{text}: {seconds:.1f} s, {receipt['frames'] / seconds:.2f} fps, encoder {receipt['render_settings']['encoder']}", flush=True)
    report = {'timeline': timeline.name, 'machine': {'system': platform.system(), 'machine': platform.machine(),
              'processor': platform.processor(), 'python': platform.python_version()}, 'runs': runs}
    write_json(args.out / 'bench.json', report)
    print(json.dumps(report, indent=2))
    return report


if __name__ == '__main__':
    main()

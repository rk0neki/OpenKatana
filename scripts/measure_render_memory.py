"""Measure the peak memory of one render's whole process tree (worker, browsers, FFmpeg), to check or recalibrate
the render queue's memory estimate (openkatana/render_queue.py, memory_estimate_gb).

Windows only: it samples Win32_Process through PowerShell's Get-CimInstance about every 0.7 s, so a peak shorter than
that can be missed. Usage:

    python scripts/measure_render_memory.py REPO TIMELINE OUTPUT_DIR WORKERS

It renders TIMELINE with stream on and prints one JSON line with the peak working set and private memory in GB."""
import csv, io, json, subprocess, sys, time
from pathlib import Path
repo, timeline, out, workers = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
code = f"import sys;sys.path.insert(0,{repo!r});from pathlib import Path;from openkatana.render import render;render(Path({timeline!r}),Path({out!r}),workers={workers},stream=True)"
proc = subprocess.Popen([sys.executable, '-c', code])
ps = "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,WorkingSetSize,PrivatePageCount,Name | ConvertTo-Csv -NoTypeInformation"
peak_ws = peak_priv = 0; peak_browsers = 0; t0 = time.time()
while proc.poll() is None:
    rows = list(csv.DictReader(io.StringIO(subprocess.run(['powershell', '-NoProfile', '-Command', ps], capture_output=True, text=True).stdout)))
    kids = {}
    for r in rows:
        kids.setdefault(r['ParentProcessId'], []).append(r)
    tree, stack = [], [str(proc.pid)]
    while stack:
        pid = stack.pop()
        for r in kids.get(pid, []):
            tree.append(r); stack.append(r['ProcessId'])
    me = next((r for r in rows if r['ProcessId'] == str(proc.pid)), None)
    if me: tree.append(me)
    ws = sum(int(r['WorkingSetSize'] or 0) for r in tree); priv = sum(int(r['PrivatePageCount'] or 0) for r in tree)
    peak_ws, peak_priv = max(peak_ws, ws), max(peak_priv, priv)
    peak_browsers = max(peak_browsers, sum(1 for r in tree if r['Name'].lower() == 'chrome.exe'))
print(json.dumps({'timeline': timeline, 'workers': workers, 'seconds': round(time.time() - t0, 1), 'exit': proc.returncode,
                  'peak_working_set_gb': round(peak_ws / 1e9, 3), 'peak_private_gb': round(peak_priv / 1e9, 3), 'chrome_processes': peak_browsers}))

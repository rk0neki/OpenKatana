'use strict';
// Studio timeline lanes: the shots, timeline titles and sticker events on a time ruler with the playhead.
//   - Drag a cut between two shots to roll it: the first shot ends later (or earlier) and the second starts later in
//     its clip by the same time, so the timeline keeps its length and nothing after the cut moves.
//   - Drag a title's or sticker event's edges to trim it, or its middle to move it.
//   - C (or "Split at playhead") cuts the shot under the playhead in two; both parts keep the shot's camera and effects.
//   - Edges snap to the playhead, frame 0, the end and every other edge within 6 px; hold Alt to place freely.
// Edits are written into the timeline as authored (frames stay frames; seconds stay seconds; "f12"-style times become
// "f<n>"), as one undoable, unsaved change. An edit the timeline contract refuses is undone with the reason shown.
// Local Studio only: a hosted Studio previews frames from the server and keeps the timeline as typed.
(() => {
  const SNAP_PX = 6, LANES = [['video', 'Video'], ['text', 'Titles'], ['stickers', 'Stickers']];
  const root = $('lanes');
  if (!root || window.OPENKATANA_HOSTED) { if (root) root.hidden = true; return; }
  let drag = null, built = null;
  const fps = () => canon.canvas.fps, total = () => canon.canvas.frames;
  const pct = f => (f / total() * 100) + '%';
  const constant = s => s.speed1 == null || s.speed1 === (s.speed ?? 1);

  // ---- The timeline as authored: which raw items can be edited, and writing times in their own form.
  function rawShots() {
    return Array.isArray(edit?.shots) && edit.shots.length === canon.shots.length && edit.shots.every(s => s && typeof s === 'object') ? edit.shots : null;
  }
  function rawItem(list, i, item) {
    const raw = Array.isArray(edit?.[list]) ? edit[list][i] : null;
    if (!raw || typeof raw !== 'object' || !('f0' in raw || 't0' in raw) || !('f1' in raw || 't1' in raw)) return null;
    if (list === 'text' && raw.text !== item.text) return null;   // written in a form Studio cannot match
    return raw;
  }
  function time(raw, key, f) {   // set a start (0) or end (1) in the raw item's own form
    const [fk, tk] = key === 0 ? ['f0', 't0'] : ['f1', 't1'];
    if (fk in raw) raw[fk] = f;
    else if (tk in raw) raw[tk] = typeof raw[tk] === 'string' ? 'f' + f : +(f / fps()).toFixed(6);
  }
  function shiftSource(raw, shot, frames) {   // start a shot `frames` output frames later in its clip
    if (shot.special) return;
    const seconds = frames * (shot.speed ?? 1) / fps(), clip = canon.clips[shot.clip];
    if ('srcf' in raw) raw.srcf = +(raw.srcf + seconds * clip.fps).toFixed(6);
    else raw.src = +((raw.src ?? 0) + seconds).toFixed(6);
  }
  async function commit(change, message) {
    const before = JSON.stringify(edit);
    remember();
    try {
      change();
      dirty = true; canon = await canonical(edit); await preview();
      if (typeof setDraftState === 'function') setDraftState();
      status(message + ' Save to keep it.');
    } catch (e) {
      edit = JSON.parse(before); canon = await canonical(edit); await preview();
      status(e.message, true);
    }
  }

  // ---- Lanes
  function items() {
    const out = {video: [], text: [], stickers: []}, shots = rawShots();
    canon.shots.forEach((s, i) => out.video.push({lane: 'video', i, f0: s.f0, f1: s.f1, label: s.special ? (s.special.type ?? 'special') : `Shot ${i + 1}`,
      sub: s.special ? '' : s.clip, editable: !!shots}));
    (canon.text ?? []).forEach((t, i) => out.text.push({lane: 'text', i, f0: t.f0, f1: t.f1, label: t.text ?? t.name ?? t.type, editable: !!rawItem('text', i, t)}));
    (canon.stickers ?? []).forEach((e, i) => out.stickers.push({lane: 'stickers', i, f0: e.f0, f1: e.f1,
      label: `${e.n ?? 1} sticker${(e.n ?? 1) === 1 ? '' : 's'}${e.track ? ' · ' + e.track : ''}`, editable: !!rawItem('stickers', i, e)}));
    return out;
  }
  function build() {
    built = canon; root.hidden = false;
    const all = items(), area = root.querySelector('.lane-area');
    for (const [lane] of LANES) {
      const track = root.querySelector(`[data-lane="${lane}"] .lane-track`); track.replaceChildren();
      for (const it of all[lane]) {
        const b = document.createElement('div');
        b.className = 'lane-block' + (lane === 'video' && it.i === selected ? ' active' : '') + (it.editable ? '' : ' locked');
        b.dataset.lane = lane; b.dataset.i = it.i;
        b.style.left = pct(it.f0); b.style.width = pct(it.f1 - it.f0);
        b.title = `${it.label}: frames ${it.f0}–${it.f1 - 1} (${((it.f1 - it.f0) / fps()).toFixed(2)} s)` + (it.editable ? '' : '. Written in a form Studio cannot edit here; use the JSON box.');
        const label = document.createElement('span'); label.textContent = it.label + (it.sub ? ' · ' + it.sub : ''); b.append(label);
        if (lane !== 'video' && it.editable) for (const side of ['l', 'r']) { const e = document.createElement('i'); e.className = 'lane-edge ' + side; e.dataset.edge = side; b.append(e); }
        track.append(b);
      }
      if (lane === 'video' && rawShots()) all.video.slice(1).forEach(it => {   // the cuts between shots
        const c = document.createElement('i'); c.className = 'lane-cut'; c.dataset.cut = it.i; c.style.left = pct(it.f0);
        c.title = `Cut at frame ${it.f0}: drag to roll it`; track.append(c);
      });
    }
    area.querySelector('.lane-playhead').style.left = pct(frame);
  }
  document.addEventListener('frame-drawn', () => {
    if (!canon?.shots) return;
    if (built !== canon) build(); else root.querySelector('.lane-playhead').style.left = pct(frame);
    root.querySelectorAll('[data-lane="video"] .lane-block').forEach(b => b.classList.toggle('active', +b.dataset.i === selected));
  });

  // ---- Dragging
  const trackWidth = () => root.querySelector('.lane-track').getBoundingClientRect().width;
  const frameAt = e => { const r = root.querySelector('.lane-track').getBoundingClientRect(); return (e.clientX - r.left) / r.width * total(); };
  function snap(f, e, own) {
    if (e.altKey) return Math.round(f);
    const reach = SNAP_PX / trackWidth() * total(), all = items();
    const edges = [0, total(), frame, ...Object.values(all).flat().filter(it => !own(it)).flatMap(it => [it.f0, it.f1])];
    const near = edges.reduce((best, x) => Math.abs(x - f) < Math.abs(best - f) ? x : best, Infinity);
    return Math.abs(near - f) <= reach ? near : Math.round(f);
  }
  root.addEventListener('pointerdown', e => {
    if (!canon || playing || jsonPending()) return;
    const cut = e.target.closest('.lane-cut'), block = e.target.closest('.lane-block');
    if (cut) {
      const i = +cut.dataset.cut, a = canon.shots[i - 1], b = canon.shots[i];
      if (!constant(a) || !constant(b)) { status('One of these shots ramps its speed; roll this cut in the JSON box.', true); return; }
      drag = {kind: 'cut', i, from: b.f0, at: b.f0, el: cut, min: a.f0 + 1, max: b.f1 - 1};
    } else if (block && block.dataset.lane !== 'video' && !block.classList.contains('locked')) {
      const lane = block.dataset.lane, i = +block.dataset.i, item = canon[lane][i];
      drag = {kind: e.target.dataset.edge ?? 'move', lane, i, el: block, f0: item.f0, f1: item.f1, start: frameAt(e), at: [item.f0, item.f1]};
    } else if (block) {   // a shot: select it
      selected = +block.dataset.i; frame = canon.shots[selected].f0; shots();
      if (typeof showInspector === 'function') showInspector('shot');
      draw().catch(err => status(err.message, true)); return;
    } else if (e.target.closest('.lane-track, .lane-ruler')) {   // seek
      frame = Math.max(0, Math.min(total() - 1, Math.floor(frameAt(e)))); draw().catch(err => status(err.message, true)); return;
    } else return;
    root.setPointerCapture(e.pointerId); e.preventDefault();
  });
  root.addEventListener('pointermove', e => {
    if (!drag) return;
    if (drag.kind === 'cut') {
      drag.at = Math.max(drag.min, Math.min(drag.max, snap(frameAt(e), e, it => it.lane === 'video')));
      drag.el.style.left = pct(drag.at); return;
    }
    const own = it => it.lane === drag.lane && it.i === drag.i, len = drag.f1 - drag.f0;
    if (drag.kind === 'l') drag.at = [Math.max(0, Math.min(drag.f1 - 1, snap(frameAt(e), e, own))), drag.f1];
    else if (drag.kind === 'r') drag.at = [drag.f0, Math.max(drag.f0 + 1, Math.min(total(), snap(frameAt(e), e, own)))];
    else {   // move: snap whichever edge lands nearer something
      const f0 = Math.round(drag.f0 + frameAt(e) - drag.start), a = snap(f0, e, own), b = snap(f0 + len, e, own) - len;
      const start = Math.abs(a - f0) <= Math.abs(b - f0) ? a : b;
      drag.at = [Math.max(0, Math.min(total() - len, start)), 0]; drag.at[1] = drag.at[0] + len;
    }
    drag.el.style.left = pct(drag.at[0]); drag.el.style.width = pct(drag.at[1] - drag.at[0]);
  });
  async function drop() {
    const d = drag; drag = null;
    if (!d) return;
    if (d.kind === 'cut') {
      if (d.at === d.from) return;
      const shotsRaw = rawShots(), a = shotsRaw[d.i - 1], b = shotsRaw[d.i], shot = canon.shots[d.i];
      await commit(() => { time(a, 1, d.at); time(b, 0, d.at); shiftSource(b, shot, d.at - d.from); },
        `Cut rolled from frame ${d.from} to ${d.at}.`);
      return;
    }
    if (d.at[0] === d.f0 && d.at[1] === d.f1) return;
    const raw = rawItem(d.lane, d.i, canon[d.lane][d.i]), name = d.lane === 'text' ? 'Title' : 'Sticker event';
    await commit(() => { time(raw, 0, d.at[0]); time(raw, 1, d.at[1]); }, `${name} ${d.i + 1} now runs frames ${d.at[0]}–${d.at[1] - 1}.`);
  }
  root.addEventListener('pointerup', () => drop().catch(e => status(e.message, true)));
  root.addEventListener('pointercancel', () => drop().catch(e => status(e.message, true)));

  // ---- Razor
  async function split() {
    if (!canon || playing || jsonPending()) return;
    const i = canon.shots.findIndex(s => s.f0 < frame && frame < s.f1), shotsRaw = rawShots();
    if (i < 0) { status('Move the playhead inside a shot (not on its first frame) to split it.', true); return; }
    if (!shotsRaw) { status('The shots are written in a form Studio cannot edit here; split in the JSON box.', true); return; }
    const shot = canon.shots[i], a = shotsRaw[i];
    if (!constant(shot)) { status('This shot ramps its speed; split it in the JSON box.', true); return; }
    if (shot.layers?.length) { status('This shot has layers timed from its start; split it in the JSON box.', true); return; }
    const at = frame;
    await commit(() => {
      const b = JSON.parse(JSON.stringify(a));
      delete b.transition; delete a.out; delete b.in;   // the cut-in stays on the first part, the cut-out on the second
      if ('f1' in a || 't1' in a) time(a, 1, at);
      if ('f0' in b) b.f0 = at; else { delete b.f0; b.t0 = 't0' in a && typeof a.t0 === 'string' ? 'f' + at : +(at / fps()).toFixed(6); }
      shiftSource(b, shot, at - shot.f0);
      edit.shots.splice(i + 1, 0, b); selected = i + 1;
    }, `Shot ${i + 1} split at frame ${at}; both parts keep its camera and effects.`);
  }
  $('razor').onclick = () => split().catch(e => status(e.message, true));
  document.addEventListener('keydown', e => {
    if (e.key !== 'c' && e.key !== 'C') return;
    if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest?.('input, textarea, select, [contenteditable="true"]')) return;
    if (root.hidden) return;
    e.preventDefault(); split().catch(err => status(err.message, true));
  });
})();

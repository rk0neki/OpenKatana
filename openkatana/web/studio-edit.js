'use strict';
// Studio editing aids: undo and redo, saved versions, safe-zone guides, moving titles on the preview, and live updates
// from the project folder. They work on studio.js's state (edit, canon, dirty, project, frame) and never save: Save
// still writes the timeline, with its revision check.
(() => {
  // ---- Undo / redo: snapshots of the timeline as authored, taken before each change. A load from disk (after a save,
  // a reload or an agent's save) starts a new history; older saved versions are under Saved versions.
  const LIMIT = 100, undo = [], redo = [];
  let moving = null, stepping = false;   // the title being dragged; an undo or redo in progress
  let handling = null, hovered = null;   // the sticker being moved; the sticker under the pointer
  const snapshot = () => JSON.stringify(edit);
  function buttons() {
    $('undo').disabled = stepping || !undo.length; $('redo').disabled = stepping || !redo.length;
    $('undo').title = undo.length ? `Undo (${undo.length})` : 'Nothing to undo';
    $('redo').title = redo.length ? `Redo (${redo.length})` : 'Nothing to redo';
  }
  window.remember = () => {
    if (!edit) return;
    const now = snapshot();
    if (undo[undo.length - 1] !== now) undo.push(now);
    if (undo.length > LIMIT) undo.shift();
    redo.length = 0; buttons();
  };
  async function show(timeline, message) {
    edit = timeline; dirty = true; jsonDraft = false;
    canon = await canonical(edit); await preview();
    if (typeof setDraftState === 'function') setDraftState();
    status(message);
  }
  async function step(from, to, word) {
    if (!from.length || !edit) return;
    if (jsonPending()) throw Error('Apply the edits in the JSON box, or reload the project, first.');
    to.push(snapshot());
    const previous = from.pop(); buttons();
    try { await show(JSON.parse(previous), word + '. Save to keep this version.'); }
    catch (e) { from.push(previous); to.pop(); buttons(); throw e; }
  }
  const run = (from, to, word) => async () => {
    if (stepping) return;
    stepping = true; buttons();
    try { await step(from, to, word); } catch (e) { status(e.message, true); } finally { stepping = false; buttons(); }
  };
  $('undo').onclick = run(undo, redo, 'Undone');
  $('redo').onclick = run(redo, undo, 'Redone');
  document.addEventListener('project-loaded', () => { undo.length = 0; redo.length = 0; buttons(); });
  document.addEventListener('keydown', e => {
    if (!(e.ctrlKey || e.metaKey) || e.altKey || e.target.closest?.('input,textarea,select,[contenteditable]')) return;
    const key = e.key.toLowerCase();
    if (key === 'z' && !e.shiftKey) { e.preventDefault(); $('undo').click(); }
    else if ((key === 'z' && e.shiftKey) || key === 'y') { e.preventDefault(); $('redo').click(); }
  });
  buttons();

  // ---- Saved versions: every save keeps the timeline it replaced (history/<revision>.json). Loading one makes it an
  // unsaved edit, so Save (with its revision check) is what brings it back.
  async function versions() {
    const list = await api('history'), box = $('versionList');
    box.replaceChildren();
    $('versionsEmpty').hidden = list.length > 0;
    for (const v of list) {
      const li = document.createElement('li'), label = document.createElement('span'), load = document.createElement('button');
      label.textContent = new Date(v.replaced_at).toLocaleString() + ' · ' + v.revision.slice(0, 8) + ' · ' + Math.ceil(v.bytes / 1024) + ' KB';
      load.textContent = 'Load'; load.className = 'text-button';
      load.onclick = async () => {
        try {
          if (jsonPending()) throw Error('Apply the edits in the JSON box, or reload the project, first.');
          const {timeline} = await api('history?revision=' + encodeURIComponent(v.revision));
          if (edit) remember();
          await show(timeline, 'Loaded the version saved before ' + label.textContent.split(' · ')[0] + '. Save to make it current; Undo goes back.');
        } catch (e) { status(e.message, true); }
      };
      li.append(label, load); box.append(li);
    }
  }
  if (window.OPENKATANA_HOSTED) $('versions').hidden = true;   // the hosted server keeps no saved versions to browse

  // ---- Review checks: with strict review mode on, an agent's render waits for every check gates.checklist lists;
  // Studio's Render goes ahead and the job records the open ones. Studio runs the two it can, frames across a clip's source and frames across the saved version, with the tools an agent uses
  // (preview_source, preview_timeline), so they are recorded the same way, and shows the frames it made. The other
  // checks are listed with the agent tool that does them. Nothing here turns strict mode off or skips a check.
  const RUNS = {inspect: 'Look at the source', preview: 'Preview the saved version'};
  function reviewFrames(images, caption) {
    const box = $('reviewFrames'), note = document.createElement('p');
    note.className = 'micro'; note.textContent = caption; box.replaceChildren(note);
    for (const src of images) {
      const img = document.createElement('img'); img.src = src; img.alt = caption; box.append(img);
    }
  }
  async function reviewChecks(data) {
    data = data ?? await api('review-checks');
    const box = $('reviewList'), open = data.missing, shown = new Set();
    box.replaceChildren();
    $('reviewCount').textContent = !data.strict ? 'off' : open.length ? `${open.length} open` : 'all done';
    $('reviewIntro').textContent = !data.strict
      ? 'Strict review mode is off for this project. An agent turns it on with set_review_policy; agents then do these checks before they render.'
      : open.length ? 'Strict review mode is on: an agent cannot render until every check below is done. You can render from here anyway to see the result; the render records which checks were open. Studio does the source and preview checks itself and shows the frames; the rest need the agent tool named.'
        : 'Every review check is done for the saved version.';
    for (const check of open) {
      if (check.kind === 'inspect' && shown.has(check.asset)) continue;   // one source used by several clips
      shown.add(check.asset);
      const li = document.createElement('li'), label = document.createElement('span');
      label.textContent = check.text; li.append(label);
      if (RUNS[check.kind]) {
        const run = document.createElement('button');
        run.className = 'text-button'; run.textContent = RUNS[check.kind];
        run.onclick = async () => {
          if (check.kind === 'preview' && dirty) { status('Save your changes first: this check previews the saved version.', true); return; }
          const all = [...box.querySelectorAll('button')];
          all.forEach(b => { b.disabled = true; });
          status(check.kind === 'preview' ? 'Rendering frames across the saved version…' : 'Making frames across the source…');
          try {
            const r = await api('review-check', {kind: check.kind, asset: check.asset});
            reviewFrames(r.images, check.kind === 'preview' ? `Frames ${r.frames.join(', ')} of the saved version` : `Frames across the source of clip ${check.clip}`);
            await reviewChecks({strict: true, missing: r.missing});
            status('Check recorded. Look over the frames under Review checks.');
          } catch (e) { all.forEach(b => { b.disabled = false; }); status(e.message, true); }
        };
        li.append(run);
      }
      box.append(li);
    }
  }
  window.showReviewChecks = () => {
    if (window.OPENKATANA_HOSTED) return;
    $('reviewChecks').open = true; reviewChecks().catch(e => status(e.message, true));
  };
  if (window.OPENKATANA_HOSTED) $('reviewChecks').hidden = true;   // the hosted server runs its own checks
  $('reviewChecks').addEventListener('toggle', () => { if ($('reviewChecks').open) reviewChecks().catch(e => status(e.message, true)); });
  document.addEventListener('project-loaded', () => { if ($('reviewChecks').open) reviewChecks().catch(() => {}); });

  // ---- Edit by transcript: the person edits the words; the server matches them to the recording (transcript_edit)
  // and the cut comes back as an unsaved edit, so Undo goes back and Save keeps it.
  const tx = {asset: $('transcriptAsset'), words: $('transcriptWords'), text: $('transcriptText'), report: $('transcriptReport')};
  async function transcriptChoices() {
    tx.asset.replaceChildren(); tx.words.replaceChildren();
    for (const a of project.assets.filter(a => a.kind === 'video')) tx.asset.append(new Option(a.name, a.id));
    for (const t of await api('transcripts')) tx.words.append(new Option(`${t.words} words · ${t.text.slice(0, 48)}`, t.path));
    tx.report.textContent = !tx.asset.options.length ? 'Import a video first.' : !tx.words.options.length ? 'No transcript yet: ask your agent to run transcribe_audio on the video.' : '';
  }
  const post = body => api('transcript-edit', body);
  $('transcriptPanel').addEventListener('toggle', () => { if ($('transcriptPanel').open) transcriptChoices().catch(e => status(e.message, true)); });
  $('transcriptLoad').onclick = async () => {
    try {
      const r = await post({asset: tx.asset.value, words: tx.words.value});
      tx.text.value = r.lines.map(l => l.text).join('\n');
      tx.report.textContent = `${r.words} words in ${r.lines.length} lines.` + (r.outside_recording ? ` ${r.outside_recording} fall outside this video.` : '');
    } catch (e) { status(e.message, true); }
  };
  $('transcriptBuild').onclick = async () => {
    try {
      if (jsonPending()) throw Error('Apply the edits in the JSON box, or reload the project, first.');
      const gap = parseFloat($('transcriptGap').value);
      const r = await post({asset: tx.asset.value, words: tx.words.value, text: tx.text.value, remove_fillers: $('transcriptFillers').checked,
                            max_gap: Number.isFinite(gap) ? gap : null});
      if (edit) remember();
      tx.report.textContent = `${r.segments.length} pieces, ${r.duration} s from ${r.recording} s; ${r.words_cut} words cut. Captions: make_captions with ${r.words_file}`;
      await show(r.timeline, 'Built the cut from the transcript. Save to keep it; Undo goes back.');
    } catch (e) { status(e.message, true); }
  };
  if (window.OPENKATANA_HOSTED) $('transcriptPanel').hidden = true;   // local projects only

  // ---- Proxies: smaller JPEG copies of large clips for the preview (built on demand, kept in .openkatana/proxies).
  $('proxies').checked = useProxies();
  $('proxies').parentElement.hidden = !!window.OPENKATANA_HOSTED;
  $('proxies').onchange = async () => {
    try {
      localStorage.setItem('openkatana.proxies', $('proxies').checked ? '1' : '0');
      if ($('proxies').checked && edit) {
        status('Making preview proxies…');
        const r = await api('proxies', {timeline: edit});
        status(r.clips ? `Preview proxies ready for ${r.clips} clip${r.clips === 1 ? '' : 's'}.` : 'No clip is large enough to need a proxy.');
      }
      if (edit) { canon = await canonical(edit); await preview(); }
    } catch (e) { status(e.message, true); }
  };
  $('versions').addEventListener('toggle', () => { if ($('versions').open) versions().catch(e => status(e.message, true)); });

  // ---- Safe zones: guides drawn over the preview only (never rendered). The platform zones are approximate areas that
  // the apps' own buttons and captions usually cover, not published specifications; check the platform before relying
  // on an exact edge. Fractions of the frame: [left, top, right, bottom] kept clear.
  const ZONES = {
    tiktok: {label: 'TikTok', clear: [.04, .1, .16, .22]},
    reels: {label: 'Instagram Reels', clear: [.04, .12, .14, .24]},
    shorts: {label: 'YouTube Shorts', clear: [.04, .1, .15, .22]},
    title: {label: 'Title safe 90% / action safe 93%', inner: [.05, .035]},
  };
  const overlay = $('guides'), g = overlay.getContext('2d');
  function pictureRect() {   // where the frame is drawn inside the (contain-fitted) preview canvas, in viewer pixels
    const out = $('output'), r = out.getBoundingClientRect(), v = out.parentElement.getBoundingClientRect();
    if (!out.width || !r.width) return null;
    const s = Math.min(r.width / out.width, r.height / out.height), w = out.width * s, h = out.height * s;
    return {x: r.left - v.left + (r.width - w) / 2, y: r.top - v.top + (r.height - h) / 2, w, h};
  }
  function guides() {
    const rect = $('output').style.display === 'block' ? pictureRect() : null;
    overlay.hidden = !rect;
    if (!rect) return;
    const ratio = window.devicePixelRatio || 1;
    Object.assign(overlay.style, {left: rect.x + 'px', top: rect.y + 'px', width: rect.w + 'px', height: rect.h + 'px'});
    overlay.width = Math.round(rect.w * ratio); overlay.height = Math.round(rect.h * ratio);
    const W = overlay.width, H = overlay.height, zone = ZONES[$('safeZone').value];
    g.clearRect(0, 0, W, H);
    if (zone?.clear) {
      const [l, t, r, b] = zone.clear;
      g.fillStyle = 'rgba(255, 80, 80, .22)';
      g.fillRect(0, 0, W, t * H); g.fillRect(0, H - b * H, W, b * H);
      g.fillRect(0, t * H, l * W, H - (t + b) * H); g.fillRect(W - r * W, t * H, r * W, H - (t + b) * H);
      g.setLineDash([6 * ratio, 4 * ratio]); g.strokeStyle = 'rgba(255, 255, 255, .85)'; g.lineWidth = ratio;
      g.strokeRect(l * W, t * H, W - (l + r) * W, H - (t + b) * H);
    } else if (zone?.inner) {
      g.setLineDash([6 * ratio, 4 * ratio]); g.lineWidth = ratio;
      for (const [m, color] of [[zone.inner[0], 'rgba(255, 255, 255, .85)'], [zone.inner[1], 'rgba(255, 200, 80, .85)']]) {
        g.strokeStyle = color; g.strokeRect(m * W, m * H, W - 2 * m * W, H - 2 * m * H);
      }
    }
    const k = W / (canon?.canvas.w || W);   // overlay pixels per canvas pixel
    if (diag?.matte && diag.mode !== 'tracks') {   // the matte, tinted
      const tint = document.createElement('canvas'); tint.width = W; tint.height = H; const t = tint.getContext('2d');
      t.drawImage(diag.matte, 0, 0, W, H); t.globalCompositeOperation = 'source-in'; t.fillStyle = 'rgba(0, 200, 255, .45)'; t.fillRect(0, 0, W, H);
      g.drawImage(tint, 0, 0);
    }
    if (diag && diag.mode !== 'matte') {
      g.lineWidth = 2 * ratio; g.font = `bold ${11 * ratio}px sans-serif`; g.textAlign = 'left'; g.textBaseline = 'bottom';
      for (const t of diag.tracks) {   // each object track's box (dashed amber where the tracker lost it)
        g.save(); g.translate(t.x * k, t.y * k); g.rotate(t.a);
        g.strokeStyle = g.fillStyle = t.lost ? 'rgba(255, 170, 0, .95)' : 'rgba(0, 230, 160, .95)';
        g.setLineDash(t.lost ? [5 * ratio, 4 * ratio] : []);
        g.strokeRect(-t.w * k / 2, -t.h * k / 2, t.w * k, t.h * k);
        const label = t.name + (t.lost ? ' (lost)' : ''), lw = g.measureText(label).width + 6 * ratio;
        g.fillStyle = 'rgba(0, 0, 0, .7)'; g.fillRect(-t.w * k / 2, -t.h * k / 2 - 15 * ratio, lw, 14 * ratio);
        g.fillStyle = g.strokeStyle; g.fillText(label, -t.w * k / 2 + 3 * ratio, -t.h * k / 2 - 3 * ratio);
        g.restore();
      }
      if (diag.face) {   // the face: both eyes, the line between them and the eye-distance circle
        const f = diag.face, a = f.a ?? 0, c = Math.cos(a) * f.D / 2 * k, s = Math.sin(a) * f.D / 2 * k, x = f.x * k, y = f.y * k;
        g.setLineDash([]); g.strokeStyle = g.fillStyle = 'rgba(255, 90, 220, .95)';
        g.beginPath(); g.moveTo(x - c, y - s); g.lineTo(x + c, y + s); g.stroke();
        for (const e of [-1, 1]) { g.beginPath(); g.arc(x + e * c, y + e * s, 3 * ratio, 0, 2 * Math.PI); g.fill(); }
        g.beginPath(); g.arc(x, y, f.D * k, 0, 2 * Math.PI); g.stroke();
        const fw = g.measureText('face').width + 6 * ratio;
        g.fillStyle = 'rgba(0, 0, 0, .7)'; g.fillRect(x + f.D * k * .75 - 3 * ratio, y - f.D * k * .75 - 13 * ratio, fw, 14 * ratio);
        g.fillStyle = 'rgba(255, 90, 220, .95)'; g.fillText('face', x + f.D * k * .75, y - f.D * k * .75);
      }
    }
    for (const p of [hovered, handling?.at].filter(Boolean)) {   // the sticker under the pointer or being moved
      g.save(); g.translate(p.x * k, p.y * k); g.rotate(p.rot); g.setLineDash([4 * ratio, 3 * ratio]);
      g.strokeStyle = '#ffe14d'; g.lineWidth = 1.5 * ratio; g.strokeRect(-p.w * k / 2 - 3 * ratio, -p.h * k / 2 - 3 * ratio, p.w * k + 6 * ratio, p.h * k + 6 * ratio);
      g.restore();
    }
    comments.filter(c => c.frame === frame && c.x != null && !c.resolved).forEach((c, k) => {   // pins on this frame
      g.setLineDash([]); g.fillStyle = '#ffe14d'; g.strokeStyle = '#111'; g.lineWidth = ratio;
      g.beginPath(); g.arc(c.x * W, c.y * H, 8 * ratio, 0, 2 * Math.PI); g.fill(); g.stroke();
      g.fillStyle = '#111'; g.font = `bold ${10 * ratio}px sans-serif`; g.textAlign = 'center'; g.textBaseline = 'middle';
      g.fillText(String(k + 1), c.x * W, c.y * H);
    });
    if (moving) {   // the title being moved
      const [x, y] = moving.at; g.setLineDash([]); g.strokeStyle = '#ffe14d'; g.lineWidth = 2 * ratio;
      g.beginPath(); g.arc(x * W, y * H, 9 * ratio, 0, 2 * Math.PI); g.stroke();
    }
  }
  $('safeZone').onchange = () => { localStorage.setItem('openkatana-safe-zone', $('safeZone').value); guides(); };
  $('safeZone').value = localStorage.getItem('openkatana-safe-zone') ?? '';
  if (!ZONES[$('safeZone').value]) $('safeZone').value = '';
  new ResizeObserver(guides).observe($('output').parentElement);
  document.addEventListener('frame-drawn', guides);

  // ---- Diagnostic overlays (never rendered): the face track, each object track's box (clip `tracks`) and the shot's
  // matte, drawn through the shot's camera from the engine's own data (OpenKatana.diagnostics). Local Studio only:
  // a hosted preview is frames from the server.
  let diag = null, diagAsked = 0;
  async function refreshDiag() {
    const mode = $('diagOverlay').value, asked = ++diagAsked;
    const found = mode && canon && !window.OPENKATANA_HOSTED ? {mode, ...(await OpenKatana.diagnostics(frame))} : null;
    if (asked !== diagAsked) return;   // a later frame asked meanwhile
    diag = found; guides();
  }
  $('diagOverlay').hidden = !!window.OPENKATANA_HOSTED;
  $('diagOverlay').value = localStorage.getItem('openkatana-diag-overlay') ?? '';
  if (![...$('diagOverlay').options].some(o => o.value === $('diagOverlay').value)) $('diagOverlay').value = '';
  $('diagOverlay').onchange = () => { localStorage.setItem('openkatana-diag-overlay', $('diagOverlay').value); refreshDiag().catch(e => status(e.message, true)); };
  document.addEventListener('frame-drawn', () => refreshDiag().catch(e => status(e.message, true)));

  // ---- Sticker handles: drag a sticker on the preview to move it, Shift + wheel to scale it, Ctrl + wheel to turn
  // it. The first edit writes the whole event as drawn (slots, ids, sizes, angles) so the other stickers stay exactly
  // where they are; a pinned event's slots are offsets from its track point in box units. Local Studio only.
  function stickersHere() {
    if (window.OPENKATANA_HOSTED || !canon || !Array.isArray(edit?.stickers) || !window.OpenKatanaStickers) return [];
    return OpenKatanaStickers.layout(frame, canon.canvas.fps).filter(p => edit.stickers[p.event] && typeof edit.stickers[p.event] === 'object');
  }
  function stickerAt([x, y]) {   // pointer in frame fractions; topmost first
    const X = x * canon.canvas.w, Y = y * canon.canvas.h;
    return stickersHere().reverse().find(p => {
      const dx = X - p.x, dy = Y - p.y, u = dx * Math.cos(p.rot) + dy * Math.sin(p.rot), v = -dx * Math.sin(p.rot) + dy * Math.cos(p.rot);
      return Math.abs(u) <= p.w / 2 + 4 && Math.abs(v) <= p.h / 2 + 4;
    }) ?? null;
  }
  function frozen(p) {   // the event as drawn, written into the timeline as authored (unrounded: siblings must not move)
    const raw = edit.stickers[p.event];
    Object.assign(raw, OpenKatanaStickers.freeze(p.event));
    return raw;
  }
  async function stickerChanged(message) {
    dirty = true; canon = await canonical(edit); await preview();
    if (typeof setDraftState === 'function') setDraftState();
    status(message + ' Save to keep it.');
  }

  // ---- Moving titles on the preview: drag a timeline title (text[] with a pos) to move it; Shift + wheel over it
  // scales it. Only titles written with pos in the saved timeline can move here; others are edited in the JSON box.
  function titlesHere() {
    if (!canon?.text || !Array.isArray(edit?.text)) return [];
    return canon.text.map((item, i) => ({item, i, raw: edit.text[i]})).filter(({item, raw}) =>
      raw && typeof raw === 'object' && raw.text === item.text && Array.isArray(item.pos) && item.anchor !== 'face' && item.anchor !== 'track'
      && (item.f0 ?? 0) <= frame && frame < (item.f1 ?? Infinity));
  }
  function pointer(e) { const r = overlay.getBoundingClientRect(); return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height]; }
  function nearest([x, y]) {
    const W = canon.canvas.w, H = canon.canvas.h;
    let best = null, bestD = Infinity;
    for (const t of titlesHere()) {
      const size = t.item.size ?? 96, dx = Math.abs(x - t.item.pos[0]) * W, dy = Math.abs(y - t.item.pos[1]) * H;
      const reachX = Math.max(60, size * String(t.item.text).length * .32), reachY = Math.max(40, size * .7);
      const d = Math.hypot(dx / reachX, dy / reachY);
      if (d < 1 && d < bestD) { best = t; bestD = d; }
    }
    return best;
  }
  const round = v => Math.round(Math.min(1, Math.max(0, v)) * 10000) / 10000;
  overlay.addEventListener('pointermove', e => {
    if (moving || handling || !canon) return;
    const title = nearest(pointer(e)), sticker = title ? null : stickerAt(pointer(e));
    overlay.style.cursor = title || sticker ? 'move' : 'default';
    if ((sticker?.event ?? -1) !== (hovered?.event ?? -1) || sticker?.k !== hovered?.k) { hovered = sticker; guides(); }
  });
  overlay.addEventListener('pointerleave', () => { if (hovered) { hovered = null; guides(); } });
  overlay.addEventListener('pointerdown', e => {
    if (e.altKey && canon) { e.preventDefault(); pin(pointer(e)).catch(err => status(err.message, true)); return; }
    if (!canon || playing || jsonPending()) return;
    const hit = nearest(pointer(e));
    if (!hit) {
      const sticker = stickerAt(pointer(e));
      if (!sticker) return;
      remember();
      handling = {...sticker, start: pointer(e), at: {...sticker}};
      overlay.setPointerCapture(e.pointerId); e.preventDefault(); return;
    }
    remember();
    const start = pointer(e);
    moving = {...hit, start, from: [...hit.item.pos], at: [...hit.item.pos]};
    overlay.setPointerCapture(e.pointerId); e.preventDefault();
  });
  overlay.addEventListener('pointermove', async e => {
    if (handling) {   // live: move the sticker in the engine's plan, then redraw
      const [x, y] = pointer(e), W = canon.canvas.w, H = canon.canvas.h, h = handling;
      const dx = (x - h.start[0]) * W, dy = (y - h.start[1]) * H;
      if (h.pinned) {
        const c = Math.cos(h.pin.a), s = Math.sin(h.pin.a), u = (dx * c + dy * s) / h.pin.w, v = (-dx * s + dy * c) / h.pin.h;
        const off = [Math.max(-10, Math.min(10, h.off[0] + u)), Math.max(-10, Math.min(10, h.off[1] + v))];
        OpenKatanaStickers.edit(h.event, h.k, {off});
      } else {
        const half = [h.w / Math.max(h.scale, 1e-3) / 2, h.h / Math.max(h.scale, 1e-3) / 2];   // keep the whole sticker in the frame, as drawing does
        OpenKatanaStickers.edit(h.event, h.k, {x: Math.min(W - half[0], Math.max(half[0], h.x + dx)), y: Math.min(H - half[1], Math.max(half[1], h.y + dy))});
      }
      await draw().catch(() => {});
      h.at = OpenKatanaStickers.layout(frame, canon.canvas.fps).find(p => p.event === h.event && p.k === h.k) ?? h.at; guides();
      return;
    }
    if (!moving) return;
    const [x, y] = pointer(e), at = [round(moving.from[0] + x - moving.start[0]), round(moving.from[1] + y - moving.start[1])];
    moving.at = at; moving.item.pos = at;   // canon is the engine's timeline: the next draw shows the move
    await draw().catch(() => {}); guides();
  });
  async function drop() {
    if (handling) {
      const h = handling; handling = null;
      const now = OpenKatanaStickers.layout(frame, canon.canvas.fps).find(p => p.event === h.event && p.k === h.k);
      if (!now || (Math.abs(now.x - h.x) < .5 && Math.abs(now.y - h.y) < .5)) { await preview(); return; }
      frozen(h);   // the moved sticker is already in the plan, so the frozen event carries the move
      await stickerChanged(`Sticker ${h.k + 1} of event ${h.event + 1} moved.`);
      return;
    }
    if (!moving) return;
    const {raw, at, from} = moving; moving = null;
    if (at[0] === from[0] && at[1] === from[1]) { await preview(); return; }
    raw.pos = at; dirty = true;
    canon = await canonical(edit); await preview();
    if (typeof setDraftState === 'function') setDraftState();
    status('Title moved to ' + at.map(v => v.toFixed(3)).join(', ') + '. Save to keep it.');
  }
  overlay.addEventListener('pointerup', () => drop().catch(e => status(e.message, true)));
  overlay.addEventListener('pointercancel', () => drop().catch(e => status(e.message, true)));
  overlay.addEventListener('wheel', e => {
    if (!(e.shiftKey || e.ctrlKey) || !canon || playing || jsonPending()) return;
    const title = e.shiftKey ? nearest(pointer(e)) : null, sticker = title ? null : stickerAt(pointer(e));
    if (sticker) {   // Shift + wheel scales, Ctrl + wheel turns (5 degrees a step)
      e.preventDefault(); remember();
      const up = e.deltaY < 0, it = e.shiftKey
        ? {size: Math.min(4000, Math.max(4, sticker.size * (up ? 1.05 : 1 / 1.05)))}
        : {rot: (((sticker.rot - (sticker.pin?.a ?? 0) + (up ? 1 : -1) * Math.PI / 36) + 3 * Math.PI) % (2 * Math.PI)) - Math.PI};
      if (it.size && sticker.pinned && edit.stickers[sticker.event].size_box != null) { status('This event sizes its stickers with size_box; edit that in the JSON box.', true); return; }
      OpenKatanaStickers.edit(sticker.event, sticker.k, it); frozen(sticker);
      stickerChanged(e.shiftKey ? `Sticker size ${Math.round(it.size)} px.` : `Sticker turned to ${Math.round(it.rot * 180 / Math.PI)}\u00b0.`).catch(err => status(err.message, true));
      return;
    }
    if (!e.shiftKey) return;
    const hit = title;
    if (!hit) return;
    e.preventDefault(); remember();
    const size = Math.round(Math.min(2000, Math.max(8, (hit.item.size ?? 96) * (e.deltaY < 0 ? 1.05 : 1 / 1.05))));
    hit.raw.size = size; dirty = true;
    canonical(edit).then(c => { canon = c; return preview(); })
      .then(() => { if (typeof setDraftState === 'function') setDraftState(); status('Title size ' + size + '. Save to keep it.'); })
      .catch(err => status(err.message, true));
  }, {passive: false});

  // ---- Comments pinned to frames (comments.json). The person adds them here; an agent lists and resolves them with
  // frame_comments. Saved at once (they are not part of the timeline), and pushed back by the live feed.
  let comments = [];
  async function loadComments() {
    if (window.OPENKATANA_HOSTED) { $('commentsPanel').hidden = true; return; }
    comments = await api('comments');
    const open = comments.filter(c => !c.resolved), list = $('commentList');
    $('commentCount').textContent = open.length ? `(${open.length} open)` : '';
    list.replaceChildren();
    for (const c of comments) {
      const li = document.createElement('li'), text = document.createElement('span'), go = document.createElement('button');
      li.className = c.resolved ? 'comment-done' : '';
      text.textContent = `Frame ${c.frame} \u00b7 ${c.author === 'agent' ? 'Agent' : 'You'}: ${c.text}` + (c.resolved ? ` \u2014 resolved${c.resolution ? ': ' + c.resolution : ''}` : '');
      go.textContent = 'Go'; go.className = 'text-button';
      go.onclick = () => { if (!canon) return; playing = false; frame = Math.min(c.frame, canon.canvas.frames - 1); draw().catch(err => status(err.message, true)); };
      li.append(text, go);
      if (!c.resolved) {
        const done = document.createElement('button'); done.textContent = 'Resolve'; done.className = 'text-button';
        done.onclick = async () => {
          const note = prompt('What changed? (optional)', ''); if (note === null) return;
          try { await api('comments', {action: 'resolve', id: c.id, note}); await loadComments(); } catch (err) { status(err.message, true); }
        };
        li.append(done);
      }
      list.append(li);
    }
    guides();
  }
  async function pin([x, y]) {
    const text = prompt(`Comment on frame ${frame}:`, ''); if (!text || !text.trim()) return;
    await api('comments', {action: 'add', frame, text, x: Math.round(x * 10000) / 10000, y: Math.round(y * 10000) / 10000});
    await loadComments(); $('commentsPanel').open = true; status('Comment pinned to frame ' + frame + '.');
  }
  document.addEventListener('project-loaded', () => loadComments().catch(e => status(e.message, true)));
  document.addEventListener('comments-changed', () => loadComments().catch(e => status(e.message, true)));

  // ---- Scopes of the previewed frame (the same Rec.709 maths as the video_scopes tool, on a sample of the pixels).
  const scope = $('scope'), scopeKind = $('scopeKind');
  if (window.OPENKATANA_HOSTED) $('scopesPanel').hidden = true;   // the hosted preview is a server picture, not this canvas
  scopeKind.value = localStorage.getItem('openkatana-scope') || 'waveform';
  function scopes() {
    if (!$('scopesPanel').open) return;
    const src = $('output'), W = src.width, H = src.height; if (!W || !H) return;
    const step = Math.max(1, Math.ceil(Math.sqrt(W * H / 250000)));   // at most ~250k samples
    const px = src.getContext('2d', {willReadFrequently: true}).getImageData(0, 0, W, H).data;
    const g = scope.getContext('2d'), SW = scope.width, SH = scope.height, kind = scopeKind.value;
    const counts = new Float32Array(SW * SH); let clipped = 0, crushed = 0, n = 0;
    const bump = (x, y) => { counts[y * SW + x]++; };
    for (let y = 0; y < H; y += step) for (let x = 0; x < W; x += step) {
      const i = 4 * (y * W + x), r = px[i], gg = px[i + 1], b = px[i + 2], l = Math.round(.2126 * r + .7152 * gg + .0722 * b);
      n++; if (l >= 253) clipped++; if (l <= 2) crushed++;
      const row = v => SH - 1 - Math.round(v / 255 * (SH - 1));
      if (kind === 'waveform') bump(Math.floor(x * SW / W), row(l));
      else if (kind === 'parade') { const c = Math.floor(x * (SW / 3) / W); bump(c, row(r)); bump(c + Math.floor(SW / 3), row(gg)); bump(c + 2 * Math.floor(SW / 3), row(b)); }
      else if (kind === 'vectorscope') {
        const Y = l / 255, cb = (b / 255 - Y) / 1.8556, cr = (r / 255 - Y) / 1.5748, s = (SH / 2 - 8) / .5;
        bump(Math.min(SW - 1, Math.max(0, Math.round(SW / 2 + cb * s))), Math.min(SH - 1, Math.max(0, Math.round(SH / 2 - cr * s))));
      } else { counts[r]++; counts[256 + gg]++; counts[512 + b]++; counts[768 + l]++; }
    }
    const img = g.createImageData(SW, SH), d = img.data;
    if (kind === 'histogram') {
      let top = 1; for (let k = 0; k < 4; k++) for (let v = 1; v < 255; v++) top = Math.max(top, counts[k * 256 + v]);
      for (let x = 0; x < SW; x++) { const v = Math.floor(x * 256 / SW);
        for (let k = 0; k < 4; k++) { const h = Math.min(SH, Math.round(counts[k * 256 + v] / top * (SH - 4)));
          for (let y = SH - h; y < SH; y++) { const o = 4 * (y * SW + x); if (k < 3) d[o + k] = 200; else for (let c = 0; c < 3; c++) d[o + c] = Math.max(d[o + c], 90); } } }
    } else {
      let top = 1; for (const c of counts) top = Math.max(top, c); const lt = Math.log1p(top);
      for (let i = 0; i < counts.length; i++) {
        const v = Math.min(255, Math.log1p(counts[i]) / lt * 255 * 1.4), o = 4 * i, x = i % SW;
        if (kind === 'parade') { const k = Math.min(2, Math.floor(x / (SW / 3))); d[o] = d[o + 1] = d[o + 2] = v / 5; d[o + k] = v; }
        else if (kind === 'waveform') { d[o] = v / 2; d[o + 1] = v; d[o + 2] = v / 2; }
        else d[o] = d[o + 1] = d[o + 2] = v;
      }
    }
    for (let i = 3; i < d.length; i += 4) d[i] = 255;
    g.putImageData(img, 0, 0);
    if (kind !== 'vectorscope' && kind !== 'histogram') {
      g.strokeStyle = 'rgba(200,200,90,.35)'; g.lineWidth = 1;
      for (const v of [16, 235]) { const y = SH - 1 - Math.round(v / 255 * (SH - 1)) + .5; g.beginPath(); g.moveTo(0, y); g.lineTo(SW, y); g.stroke(); }
    }
    $('scopeStats').textContent = `clipped ${(clipped / n * 100).toFixed(1)}% \u00b7 crushed ${(crushed / n * 100).toFixed(1)}%`;
  }
  scopeKind.onchange = () => { localStorage.setItem('openkatana-scope', scopeKind.value); scopes(); };
  $('scopesPanel').addEventListener('toggle', scopes);
  document.addEventListener('frame-drawn', scopes);

  // ---- Live updates: the server pushes a change event when the project, a render job or the comments change, so
  // Studio reloads at once instead of every few seconds. Polling comes back if the stream drops.
  if (window.EventSource && !window.OPENKATANA_HOSTED) {
    const source = new EventSource('/api/events');
    let fallback = null;
    const live = on => {
      window.OPENKATANA_LIVE = on; $('liveState').textContent = on ? 'LIVE' : '';
      clearInterval(fallback); fallback = on ? setInterval(() => { syncProject(); jobs().catch(() => {}); }, 30000) : null;
    };
    source.addEventListener('change', e => {
      const changed = JSON.parse(e.data);
      if (changed.project) syncProject();
      if (changed.jobs) jobs().catch(err => status(err.message, true));
      if (changed.comments) document.dispatchEvent(new Event('comments-changed'));
    });
    source.onopen = () => live(true);
    source.onerror = () => live(false);
  }
})();

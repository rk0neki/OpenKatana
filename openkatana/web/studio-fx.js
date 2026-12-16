'use strict';
// Studio effect inspector: the selected shot's local effects (shot `fx`), one control per field, built from
// /api/effect-schema (the validators' own tables), plus a keyframe curve editor for number fields.
//   - A field whose value the control cannot show exactly (an audio binding, a cubic-bezier ease, a colour written
//     another way, point keyframes...) is shown as JSON and left as written until it is edited.
//   - Keyframe times are seconds from the shot start minus the effect's `at`, written on the frame grid
//     (round(frame / fps - at, 6)); keys stay in time order, at most max_keys of them.
//   - Every change goes through the timeline contract as one undoable, unsaved edit; a change it refuses is undone with
//     the reason shown.
// Local Studio only: a hosted Studio previews frames from the server and keeps the timeline as typed.
(() => {
  const box = $('fxInspector');
  if (!box || window.OPENKATANA_HOSTED) { if (box) box.hidden = true; return; }
  const list = $('fxList'), note = $('fxNote'), adder = $('fxAdd'), editor = $('fxKeys'), curve = $('fxCurve');
  let schema = null, shown = '', asJson = new Set(), keys = null, drag = null, view = null;
  const fps = () => canon.canvas.fps;
  const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
  const isKeys = v => Array.isArray(v) && v.length > 0 && Array.isArray(v[0]);
  const clampTo = (v, s) => Math.min(s.max, Math.max(s.min, v));
  const tidy = v => +(+v).toPrecision(8);

  // ---- The shot as authored
  function rawShot() {
    const shots = Array.isArray(edit?.shots) && edit.shots.length === canon?.shots?.length ? edit.shots : null;
    const raw = shots?.[selected];
    return raw && typeof raw === 'object' && !canon.shots[selected].special ? raw : null;
  }
  const effects = raw => raw && raw.fx && typeof raw.fx === 'object' && !Array.isArray(raw.fx) ? raw.fx : null;
  async function commit(change, message) {
    const before = JSON.stringify(edit);
    remember();
    try {
      change(rawShot());
      dirty = true; canon = await canonical(edit); await preview();
      if (typeof setDraftState === 'function') setDraftState();
      status(message + ' Save to keep it.');
    } catch (e) {
      edit = JSON.parse(before); canon = await canonical(edit); await preview();
      status(e.message, true);
    }
    render(true);
  }
  const params = (raw, name) => {   // the effect's parameter object, made writable (true is the same as {})
    if (raw.fx[name] === true || raw.fx[name] == null) raw.fx[name] = {};
    return raw.fx[name];
  };
  const setField = (name, k, v) => commit(raw => { params(raw, name)[k] = v; }, `${name}.${k} set.`);

  // ---- Controls
  function placeholder(spec) {   // the value a newly added field starts at: valid, close to neutral
    const inRange = v => spec.min <= v && v <= spec.max;
    const n = () => (inRange(0) ? 0 : inRange(1) ? 1 : spec.min);
    switch (spec.type) {
      case 'number': case 'keyed': return n();
      case 'point': case 'keyed_point': { const c = inRange(.5) ? .5 : n(); return [c, c]; }
      case 'choice': return spec.choices[0];
      case 'bool': return false;
      case 'color': return '#ffffff';
      default: return undefined;   // text and JSON fields wait for a value
    }
  }
  function fits(spec, v) {
    switch (spec.type) {
      case 'number': return typeof v === 'number';
      case 'keyed': return typeof v === 'number' || (isKeys(v) && v.every(k => typeof k[1] === 'number' && (k.length < 3 || typeof k[2] === 'string')));
      case 'point': case 'keyed_point': return Array.isArray(v) && v.length === 2 && v.every(x => typeof x === 'number');
      case 'choice': return spec.choices.includes(v);
      case 'bool': return typeof v === 'boolean';
      case 'color': return typeof v === 'string' && (/^#[0-9a-f]{6}$/i.test(v) || (spec.none && v === 'none'));
      case 'text': return typeof v === 'string';
      default: return false;
    }
  }
  function jsonInput(name, k, v, hint) {
    const input = el('input', {className: 'fx-json', value: v === undefined ? '' : JSON.stringify(v), placeholder: hint || 'JSON value', spellcheck: false});
    input.setAttribute('aria-label', `${name} ${k} (JSON)`);
    input.addEventListener('change', () => {
      let value; try { value = JSON.parse(input.value); } catch { return status(`${k}: not valid JSON`, true); }
      setField(name, k, value);
    });
    return input;
  }
  function control(name, k, spec, v) {
    const id = `${name}.${k}`, label = `${name} ${k}`;
    if (asJson.has(id) || spec.type === 'json' || (v !== undefined && !fits(spec, v))) return jsonInput(name, k, v, spec.hint);
    const number = (value, onSet, s = spec) => {
      const input = el('input', {type: 'number', value, step: s.integer ? 1 : 'any', min: s.min, max: s.max});
      input.setAttribute('aria-label', label);
      input.addEventListener('change', () => { const x = parseFloat(input.value); if (!Number.isFinite(x)) return status(`${k}: a number`, true); onSet(x); });
      return input;
    };
    switch (spec.type) {
      case 'number': return number(v, x => setField(name, k, x));
      case 'keyed': {
        const open = el('button', {className: 'fx-keys-button', textContent: isKeys(v) ? `◆ ${v.length} key${v.length === 1 ? '' : 's'}` : '◆', title: 'Keyframes'});
        open.dataset.keys = id; open.addEventListener('click', () => openKeys(name, k));
        return isKeys(v) ? open : el('span', {className: 'fx-pair'}, number(v, x => setField(name, k, x)), open);
      }
      case 'point': case 'keyed_point':
        return el('span', {className: 'fx-pair'}, ...[0, 1].map(i => number(v[i], x => { const p = [...v]; p[i] = x; setField(name, k, p); })));
      case 'choice': {
        const s = el('select'); s.setAttribute('aria-label', label);
        for (const c of spec.choices) s.append(el('option', {value: c, textContent: c, selected: c === v}));
        s.addEventListener('change', () => setField(name, k, s.value)); return s;
      }
      case 'bool': {
        const c = el('input', {type: 'checkbox', checked: v}); c.setAttribute('aria-label', label);
        c.addEventListener('change', () => setField(name, k, c.checked)); return c;
      }
      case 'color': {
        const c = el('input', {type: 'color', value: v === 'none' ? '#ffffff' : v}); c.setAttribute('aria-label', label);
        c.addEventListener('change', () => setField(name, k, c.value));
        if (!spec.none) return c;
        const off = el('label', {className: 'micro'}, el('input', {type: 'checkbox', checked: v === 'none'}), ' none');
        off.firstChild.addEventListener('change', e => setField(name, k, e.target.checked ? 'none' : c.value));
        return el('span', {className: 'fx-pair'}, c, off);
      }
      default: {   // text, or picked from the timeline's clips or declared fonts
        const t = textInput(spec, v, label);
        t.addEventListener('change', () => { if (t.value) setField(name, k, t.value); }); return t;
      }
    }
  }
  const sources = {clips: () => Object.keys(canon.clips ?? {}), fonts: () => [...new Set((canon.fonts ?? []).map(f => f.family).filter(Boolean))]};
  function textInput(spec, v, label) {
    if (!spec.from) { const t = el('input', {value: v ?? '', placeholder: spec.hint || ''}); t.setAttribute('aria-label', label); return t; }
    const names = sources[spec.from](), s = el('select', {title: spec.hint || ''}); s.setAttribute('aria-label', label);
    s.append(el('option', {value: '', textContent: names.length ? 'Choose…' : `No ${spec.from === 'clips' ? 'clips' : 'declared fonts'} yet`}));
    for (const n of (v && !names.includes(v) ? [v, ...names] : names)) s.append(el('option', {value: n, textContent: n, selected: n === v}));
    return s;
  }
  function effectBox(name, value, fields) {
    const p = value === true ? {} : value;
    const head = el('legend', {}, el('span', {textContent: name}));
    const remove = el('button', {className: 'icon-button', textContent: '×', title: `Remove ${name}`});
    remove.addEventListener('click', () => commit(raw => { delete raw.fx[name]; }, `${name} removed.`));
    head.append(remove);
    const box = el('fieldset', {className: 'fx-effect'}, head); box.dataset.effect = name;
    if (p === false) {
      const on = el('button', {textContent: 'Turn on'});
      on.addEventListener('click', () => commit(raw => { raw.fx[name] = {}; }, `${name} on.`));
      box.append(el('p', {className: 'micro', textContent: 'Off (false).'}), on); return box;
    }
    if (!fields) { box.append(el('p', {className: 'micro', textContent: 'Edit this effect in the timeline JSON box.'})); return box; }
    for (const [k, v] of Object.entries(p)) {
      const spec = fields[k];
      const row = el('div', {className: 'fx-row'}, el('label', {textContent: k, title: spec?.hint || ''}));
      row.dataset.field = k;
      row.append(spec ? control(name, k, spec, v) : jsonInput(name, k, v));
      if (spec && spec.type !== 'json') {
        const id = `${name}.${k}`, j = el('button', {className: 'fx-mini', textContent: '{}', title: 'Edit as JSON', ariaPressed: String(asJson.has(id))});
        j.addEventListener('click', () => { asJson.has(id) ? asJson.delete(id) : asJson.add(id); render(true); });
        row.append(j);
      }
      const x = el('button', {className: 'fx-mini', textContent: '×', title: `Remove ${k}`});
      x.addEventListener('click', () => commit(raw => { delete params(raw, name)[k]; }, `${name}.${k} removed.`));
      row.append(x); box.append(row);
    }
    const missing = Object.keys(fields).filter(k => !(k in p));
    if (missing.length) {
      const add = el('select', {className: 'fx-add-field'}, el('option', {value: '', textContent: 'Add field…'}));
      add.setAttribute('aria-label', `Add a field to ${name}`);
      for (const k of missing) add.append(el('option', {value: k, textContent: k}));
      add.addEventListener('change', () => {
        const k = add.value, v = placeholder(fields[k]); if (!k) return;
        if (v === undefined) {   // text or JSON: wait for the value
          const row = el('div', {className: 'fx-row'}, el('label', {textContent: k}), control(name, k, fields[k], undefined));
          row.dataset.field = k; add.replaceWith(row); row.querySelector('input')?.focus(); return;
        }
        setField(name, k, v);
      });
      box.append(add);
    }
    return box;
  }

  // ---- The panel
  function render(force) {
    if (!schema || !canon?.shots) return;
    const raw = rawShot(), fx = effects(raw), sig = selected + '|' + JSON.stringify(fx ?? null) + '|' + JSON.stringify(canon.canvas);
    if (!force && sig === shown) return drawKeys();
    shown = sig; list.replaceChildren();
    adder.disabled = $('fxAddButton').disabled = !raw;
    if (!raw || (raw.fx !== undefined && !fx)) {
      note.textContent = 'This shot is written in a form the inspector cannot edit; use the timeline JSON box.';
      adder.disabled = $('fxAddButton').disabled = true; closeKeys(); return;
    }
    const local = Object.entries(fx ?? {}).filter(([n]) => n.startsWith('local_'));
    note.textContent = local.length ? `Shot ${selected + 1}: ${local.length} local effect${local.length === 1 ? '' : 's'}.` : `Shot ${selected + 1} has no local effects.`;
    for (const [name, value] of local) list.append(effectBox(name, value, schema.effects[name]?.fields));
    if (keys && (keys.shot !== selected || fx?.[keys.name]?.[keys.field] === undefined)) closeKeys();
    drawKeys();
  }
  function fillAdder() {
    adder.replaceChildren(el('option', {value: '', textContent: 'Choose an effect…'}));
    const byPack = {};
    for (const [n, e] of Object.entries(schema.effects)) (byPack[e.pack] ??= []).push(n);
    for (const [pack, names] of Object.entries(byPack)) adder.append(el('optgroup', {label: pack}, ...names.map(n => el('option', {value: n, textContent: n}))));
  }
  function addEffect(name, start) {
    commit(raw => {
      if (raw.fx === undefined) raw.fx = {};
      else if (!effects(raw)) throw Error('This shot\'s fx is written in a form the inspector cannot edit; use the timeline JSON box.');
      raw.fx[name] = start;
    }, `${name} added.`);
  }
  $('fxAddButton').addEventListener('click', () => {
    const name = adder.value, needs = $('fxNeeds'); needs.replaceChildren(); needs.hidden = true;
    if (!name) return status('Choose an effect to add.', true);
    if (effects(rawShot())?.[name] !== undefined) return status(`${name} is already on this shot.`, true);
    const effect = schema.effects[name], start = JSON.parse(JSON.stringify(effect.start ?? {}));
    if (!effect.required.length) return addEffect(name, start);
    // fields the effect cannot do without: ask for them first
    const inputs = effect.required.map(k => [k, textInput(effect.fields[k], undefined, `${name} ${k}`)]);
    const ok = el('button', {textContent: `Add ${name}`}), cancel = el('button', {textContent: 'Cancel'});
    needs.append(el('p', {className: 'micro', textContent: `${name} needs ${effect.required.join(' and ')}.`}),
      ...inputs.map(([k, input]) => el('div', {className: 'fx-row'}, el('label', {textContent: k, title: effect.fields[k].hint || ''}), input)),
      el('div', {className: 'row fx-key-actions'}, ok, cancel));
    needs.hidden = false; inputs[0][1].focus();
    cancel.addEventListener('click', () => { needs.replaceChildren(); needs.hidden = true; });
    ok.addEventListener('click', () => {
      const missing = inputs.filter(([, input]) => !input.value).map(([k]) => k);
      if (missing.length) return status(`${name} needs ${missing.join(' and ')}.`, true);
      for (const [k, input] of inputs) start[k] = input.value;
      needs.replaceChildren(); needs.hidden = true; addEffect(name, start);
    });
  });

  // ---- Keyframe curve editor (number fields)
  function openKeys(name, field) { keys = {shot: selected, name, field, sel: 0}; editor.hidden = false; $('fxKeysTitle').textContent = `${name}.${field}`; view = null; drawKeys(); }
  function closeKeys() { keys = null; drag = null; editor.hidden = true; }
  $('fxKeysClose').addEventListener('click', closeKeys);
  const spec = () => schema.effects[keys.name].fields[keys.field];
  const shotInfo = () => { const s = canon.shots[keys.shot], p = effects(rawShot())?.[keys.name]; return {f0: s.f0, n: s.f1 - s.f0, at: (p && typeof p === 'object' && p.at) || 0}; };
  function current() {   // the field's keys (a working copy while dragging), or null when it holds a plain number
    if (drag) return drag.keys;
    const v = effects(rawShot())?.[keys.name]?.[keys.field];
    return isKeys(v) ? v : null;
  }
  const plain = () => { const v = effects(rawShot())?.[keys.name]?.[keys.field]; return typeof v === 'number' ? v : placeholder(spec()); };
  const timeOf = (k, info) => +(k / fps() - info.at).toFixed(6);
  function scale() {   // value range shown: the keys' range with room, held while dragging
    if (drag && view) return view;
    const s = spec(), ks = current(), vals = ks ? ks.map(k => k[1]) : [plain()];
    let lo = Math.min(...vals), hi = Math.max(...vals); const pad = Math.max((hi - lo) * .25, Math.abs(hi) * .1, (s.max - s.min) * .01, 1e-3);
    lo = Math.max(s.min, lo - pad); hi = Math.min(s.max, hi + pad); if (hi <= lo) hi = lo + 1e-3;
    return (view = {lo, hi});
  }
  const M = 14;
  const geom = () => { const info = shotInfo(); return {info, W: curve.width, H: curve.height, ...scale()}; };
  const xOfT = (t, g) => M + ((t + g.info.at) * fps()) / Math.max(1, g.info.n) * (g.W - 2 * M);
  const yOfV = (v, g) => g.H - M - (v - g.lo) / (g.hi - g.lo) * (g.H - 2 * M);
  const frameOfX = (x, g) => Math.round((x - M) / (g.W - 2 * M) * g.info.n);
  const valueOfY = (y, g) => g.lo + (g.H - M - y) / (g.H - 2 * M) * (g.hi - g.lo);
  function drawKeys() {
    if (!keys || editor.hidden || !schema || !canon?.shots?.[keys.shot]) return;
    const g = geom(), c = curve.getContext('2d'), ks = current(), shape = window.OpenKatanaLocal?.util?.keyedT;
    c.clearRect(0, 0, g.W, g.H); c.fillStyle = 'rgba(127,127,127,.08)'; c.fillRect(0, 0, g.W, g.H);
    c.strokeStyle = 'rgba(127,127,127,.35)'; c.lineWidth = 1; c.font = '11px system-ui, sans-serif'; c.fillStyle = 'rgba(127,127,127,.9)';
    for (const v of [g.lo, (g.lo + g.hi) / 2, g.hi]) { const y = yOfV(v, g); c.beginPath(); c.moveTo(M, y); c.lineTo(g.W - M, y); c.stroke(); c.fillText(String(tidy(v.toFixed(3))), M + 2, y - 2); }
    const ph = frame - g.info.f0;
    if (ph >= 0 && ph <= g.info.n) { const x = M + ph / Math.max(1, g.info.n) * (g.W - 2 * M); c.strokeStyle = '#e0457b'; c.beginPath(); c.moveTo(x, 0); c.lineTo(x, g.H); c.stroke(); }
    c.strokeStyle = '#3b82f6'; c.lineWidth = 2; c.beginPath();
    for (let x = M; x <= g.W - M; x++) {
      const t = (x - M) / (g.W - 2 * M) * g.info.n / fps() - g.info.at, v = ks ? shape(ks, t, 0) : plain();
      const y = yOfV(v, g); x === M ? c.moveTo(x, y) : c.lineTo(x, y);
    }
    c.stroke();
    (ks ?? []).forEach((k, i) => {
      const x = Math.min(g.W - M, Math.max(M, xOfT(k[0], g))), y = yOfV(k[1], g);
      c.beginPath(); c.moveTo(x, y - 6); c.lineTo(x + 6, y); c.lineTo(x, y + 6); c.lineTo(x - 6, y); c.closePath();
      c.fillStyle = i === keys.sel ? '#f59e0b' : '#ffffff'; c.fill(); c.strokeStyle = '#1f2937'; c.lineWidth = 1.5; c.stroke();
    });
    const sel = ks?.[keys.sel], ease = $('fxKeyEase');
    ease.disabled = $('fxKeyDelete').disabled = !sel;
    ease.value = !sel || sel.length < 3 ? '' : typeof sel[2] === 'string' ? sel[2] : 'custom';
    $('fxKeyInfo').textContent = sel ? `Key ${keys.sel + 1} of ${ks.length}: ${sel[0]} s (frame ${Math.round((sel[0] + g.info.at) * fps())} of the shot), value ${sel[1]}` :
      ks ? 'Select a key.' : `No keys yet: the value is ${plain()} throughout. Add a key at the playhead.`;
  }
  const writeKeys = (ks, message) => commit(raw => {
    const p = params(raw, keys.name);
    if (!ks.length) throw Error('A field needs at least one key.');
    if (ks.length > schema.max_keys) throw Error(`At most ${schema.max_keys} keyframes.`);
    p[keys.field] = ks;
  }, message);
  $('fxKeyAdd').addEventListener('click', () => {
    if (!keys) return;
    const info = shotInfo(), k = frame - info.f0, t = timeOf(k, info), ks = current() ?? [];
    if (k < 0 || k > info.n) return status('Move the playhead into this shot first.', true);
    if (t < 0) return status(`The playhead is before this effect starts (at ${info.at} s).`, true);
    if (ks.some(key => Math.abs(key[0] - t) < 1e-6)) return status('There is already a key at the playhead.', true);
    const v = ks.length ? window.OpenKatanaLocal.util.keyedT(ks, t, 0) : plain();
    const next = [...ks.map(key => [...key]), [t, tidy(clampTo(v, spec()))]].sort((a, b) => a[0] - b[0]);
    keys.sel = next.findIndex(key => key[0] === t); view = null;
    writeKeys(next, `Key added to ${keys.name}.${keys.field}.`);
  });
  function deleteKey() {
    const ks = current(); if (!ks?.[keys.sel]) return;
    if (ks.length === 1) return commit(raw => { params(raw, keys.name)[keys.field] = ks[0][1]; }, `Last key removed; ${keys.field} keeps its value.`);
    const next = ks.filter((_, i) => i !== keys.sel).map(key => [...key]); keys.sel = Math.max(0, keys.sel - 1); view = null;
    writeKeys(next, `Key removed from ${keys.name}.${keys.field}.`);
  }
  $('fxKeyDelete').addEventListener('click', deleteKey);
  curve.addEventListener('keydown', e => { if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); deleteKey(); } });
  $('fxKeyEase').addEventListener('change', e => {
    const ks = current(); if (!ks?.[keys.sel] || e.target.value === 'custom') return;
    const next = ks.map(key => [...key]), key = next[keys.sel];
    if (e.target.value) key[2] = e.target.value; else key.length = 2;
    writeKeys(next, `Ease set on key ${keys.sel + 1}.`);
  });
  const at = e => { const r = curve.getBoundingClientRect(); return [(e.clientX - r.left) * curve.width / r.width, (e.clientY - r.top) * curve.height / r.height]; };
  curve.addEventListener('pointerdown', e => {
    const ks = current(); if (!keys || !ks) return;
    const [x, y] = at(e), g = geom();
    const hit = ks.findIndex(k => Math.abs(Math.min(g.W - M, Math.max(M, xOfT(k[0], g))) - x) < 8 && Math.abs(yOfV(k[1], g) - y) < 8);
    if (hit < 0) return;
    keys.sel = hit; view = scale(); drag = {keys: ks.map(k => [...k]), moved: false};
    curve.setPointerCapture(e.pointerId); curve.focus(); drawKeys();
  });
  curve.addEventListener('pointermove', e => {
    if (!drag) return;
    const [x, y] = at(e), g = geom(), ks = drag.keys, i = keys.sel, s = spec();
    // a key stays strictly between its neighbours, on the frame grid, at time 0 or later
    let k = frameOfX(x, g);
    const lo = i > 0 ? Math.floor((ks[i - 1][0] + g.info.at) * fps() + 1e-6) + 1 : Math.ceil(g.info.at * fps() - 1e-6);
    const hi = i < ks.length - 1 ? Math.ceil((ks[i + 1][0] + g.info.at) * fps() - 1e-6) - 1 : g.info.n;   // the last key stays in the shot
    k = Math.max(lo, Math.min(hi, k));
    if (lo > hi) return;
    ks[i][0] = timeOf(k, g.info); ks[i][1] = tidy(clampTo(valueOfY(y, g), s));
    if (s.integer) ks[i][1] = Math.round(ks[i][1]);
    drag.moved = true; drawKeys();
  });
  const drop = () => {
    if (!drag) return;
    const d = drag; drag = null; view = null;
    if (d.moved) writeKeys(d.keys, `Key ${keys.sel + 1} moved.`); else drawKeys();
  };
  curve.addEventListener('pointerup', drop); curve.addEventListener('pointercancel', drop);
  curve.addEventListener('dblclick', e => {   // add a key at the clicked frame and value
    const ks = current(); if (!keys) return;
    const [x, y] = at(e), g = geom(), k = Math.max(0, Math.min(g.info.n, frameOfX(x, g))), t = timeOf(k, g.info);
    if (t < 0) return status(`That frame is before this effect starts (at ${g.info.at} s).`, true);
    if ((ks ?? []).some(key => Math.abs(key[0] - t) < 1e-6)) return;
    const next = [...(ks ?? []).map(key => [...key]), [t, tidy(clampTo(valueOfY(y, g), spec()))]].sort((a, b) => a[0] - b[0]);
    keys.sel = next.findIndex(key => key[0] === t); view = null;
    writeKeys(next, `Key added to ${keys.name}.${keys.field}.`);
  });

  document.addEventListener('frame-drawn', () => render(false));
  fetch('/api/effect-schema').then(r => r.json()).then(s => {
    schema = s;
    const ease = $('fxKeyEase');
    ease.replaceChildren(el('option', {value: '', textContent: 'linear (default)'}), ...s.eases.map(n => el('option', {value: n, textContent: n})),
      el('option', {value: 'custom', textContent: 'cubic-bezier (JSON)', disabled: true}));
    fillAdder(); render(true);
  }).catch(e => status('Effect inspector: ' + e.message, true));
})();

// Colour effects as an OpenKatana effect pack (Lift/Gamma/Gain, Curves, 3D LUT). Parameters are documented in
// docs/TIMELINE.md; validation is in openkatana/fx_color.py. They come after the stylize effects and before letterbox
// (order 66..68), so letterbox bars stay black. Every result is computed per 8-bit channel value or per pixel with plain
// arithmetic, so it is the same in every worker.
(() => {
  const {register, util} = OpenKatanaLocal;
  const {keyedT} = util;
  const three = (v, d) => (Array.isArray(v) ? v : [v ?? d, v ?? d, v ?? d]);
  const clamp01 = v => (v < 0 ? 0 : v > 1 ? 1 : v);

  // Apply per-channel tables (256 entries, 0..1 floats), then saturation round Rec.709 luma, then mix with the input.
  function grade(ctx, s, tables, sat, mix) {
    const {W: w, H: h} = s, im = ctx.getImageData(0, 0, w, h), d = im.data;
    const [tr, tg, tb] = tables;
    for (let i = 0; i < d.length; i += 4) {
      let r = tr[d[i]], g = tg[d[i + 1]], b = tb[d[i + 2]];
      if (sat !== 1) { const y = .2126 * r + .7152 * g + .0722 * b; r = y + (r - y) * sat; g = y + (g - y) * sat; b = y + (b - y) * sat; }
      if (mix !== 1) { r = d[i] / 255 + (r - d[i] / 255) * mix; g = d[i + 1] / 255 + (g - d[i + 1] / 255) * mix; b = d[i + 2] / 255 + (b - d[i + 2] / 255) * mix; }
      d[i] = Math.round(clamp01(r) * 255); d[i + 1] = Math.round(clamp01(g) * 255); d[i + 2] = Math.round(clamp01(b) * 255);
    }
    ctx.putImageData(im, 0, 0);
  }
  const table = f => Float64Array.from({length: 256}, (_, x) => f(x / 255));

  // local_lift_gamma_gain: per channel, y = (gain * (x + lift * (1 - x))) ^ (1 / gamma) for x in 0..1 (lift raises the
  // blacks, gain scales the whites, gamma bends the mids), then saturation (1 = unchanged) round Rec.709 luma. lift,
  // gamma and gain are one number for all channels or [r, g, b].
  register('local_lift_gamma_gain', {order: 66, draw(ctx, p, s) {
    const t = s.elapsed - (p.at ?? 0); if (t < 0) return;
    const L = three(p.lift, 0), G = three(p.gamma, 1), K = three(p.gain, 1), sat = p.saturation ?? 1, mix = keyedT(p.mix, t, 1);
    if (mix <= 0) return;
    grade(ctx, s, [0, 1, 2].map(c => table(x => { const y = K[c] * (x + L[c] * (1 - x)); return y <= 0 ? 0 : Math.pow(y, 1 / G[c]); })), sat, mix);
  }});

  // local_curves: RGB curves through 2..16 points [x, y] (0..1), joined by a monotone cubic (it never overshoots
  // between points); flat before the first point and after the last. Each channel's curve applies first, then master.
  function monotone(points) {
    const n = points.length, xs = points.map(p => p[0]), ys = points.map(p => p[1]), m = new Array(n), dk = [];
    for (let k = 0; k < n - 1; k++) dk.push((ys[k + 1] - ys[k]) / (xs[k + 1] - xs[k]));
    m[0] = dk[0]; m[n - 1] = dk[n - 2];
    for (let k = 1; k < n - 1; k++) m[k] = dk[k - 1] * dk[k] <= 0 ? 0 : (dk[k - 1] + dk[k]) / 2;
    for (let k = 0; k < n - 1; k++) {   // Fritsch-Carlson: keep each piece monotone
      if (dk[k] === 0) { m[k] = 0; m[k + 1] = 0; continue; }
      const a = m[k] / dk[k], b = m[k + 1] / dk[k], q = a * a + b * b;
      if (q > 9) { const tau = 3 / Math.sqrt(q); m[k] = tau * a * dk[k]; m[k + 1] = tau * b * dk[k]; }
    }
    return x => {
      if (x <= xs[0]) return ys[0];
      if (x >= xs[n - 1]) return ys[n - 1];
      let k = 0; while (x > xs[k + 1]) k++;
      const hk = xs[k + 1] - xs[k], u = (x - xs[k]) / hk, u2 = u * u, u3 = u2 * u;
      return (2 * u3 - 3 * u2 + 1) * ys[k] + (u3 - 2 * u2 + u) * hk * m[k] + (-2 * u3 + 3 * u2) * ys[k + 1] + (u3 - u2) * hk * m[k + 1];
    };
  }
  register('local_curves', {order: 67, draw(ctx, p, s) {
    const t = s.elapsed - (p.at ?? 0); if (t < 0) return;
    const mix = keyedT(p.mix, t, 1); if (mix <= 0) return;
    const master = p.master ? monotone(p.master) : (x => x);
    const tables = ['red', 'green', 'blue'].map(c => { const f = p[c] ? monotone(p[c]) : (x => x); return table(x => master(clamp01(f(x)))); });
    grade(ctx, s, tables, 1, mix);
  }});

  // local_lut: a .cube file in the project (3D with trilinear interpolation, or 1D per channel), its DOMAIN_MIN/MAX
  // honoured; intensity (0..1, keyframable) mixes it with the input. Files are read once per page.
  const luts = new Map();
  function parseCube(text) {
    let kind = null, size = 0; const dmin = [0, 0, 0], dmax = [1, 1, 1], data = [];
    for (const raw of text.split(/\r?\n/)) {
      const line = raw.split('#')[0].trim(); if (!line) continue;
      const parts = line.split(/\s+/), word = parts[0].toUpperCase();
      if (word === 'TITLE') continue;
      if (word === 'LUT_3D_SIZE' || word === 'LUT_1D_SIZE') { kind = word === 'LUT_3D_SIZE' ? '3d' : '1d'; size = Number(parts[1]); continue; }
      if (word === 'DOMAIN_MIN' || word === 'DOMAIN_MAX') { (word === 'DOMAIN_MIN' ? dmin : dmax).splice(0, 3, ...parts.slice(1, 4).map(Number)); continue; }
      data.push(Number(parts[0]), Number(parts[1]), Number(parts[2]));
    }
    return {kind, size, dmin, dmax, data: Float64Array.from(data)};
  }
  async function lutFile(path) {
    if (!luts.has(path)) luts.set(path, fetch('/project/' + path.split('/').map(encodeURIComponent).join('/'))
      .then(r => { if (!r.ok) throw Error(`local_lut: ${path}: HTTP ${r.status}`); return r.text(); }).then(parseCube));
    return luts.get(path);
  }
  register('local_lut', {order: 68, async draw(ctx, p, s) {
    const t = s.elapsed - (p.at ?? 0); if (t < 0) return;
    const mix = keyedT(p.intensity, t, 1); if (mix <= 0) return;
    const lut = await lutFile(p.lut), {size: N, data, dmin, dmax} = lut;
    const scale = [0, 1, 2].map(c => (N - 1) / (dmax[c] - dmin[c]));
    const pos = (v, c) => { const x = (v / 255 - dmin[c]) * scale[c]; return x < 0 ? 0 : x > N - 1 ? N - 1 : x; };
    if (lut.kind === '1d') {
      const tables = [0, 1, 2].map(c => table(x => { const q = pos(x * 255, c), i = Math.min(N - 2, Math.floor(q)), f = q - i; return data[3 * i + c] + (data[3 * (i + 1) + c] - data[3 * i + c]) * f; }));
      grade(ctx, s, tables, 1, mix); return;
    }
    // per-axis positions for every 8-bit value, then trilinear interpolation between the 8 surrounding entries
    const axis = [0, 1, 2].map(c => { const i0 = new Int32Array(256), fr = new Float64Array(256);
      for (let v = 0; v < 256; v++) { const q = pos(v, c), i = Math.min(N - 2, Math.floor(q)); i0[v] = i; fr[v] = q - i; } return [i0, fr]; });
    const [[ri, rf], [gi, gf], [bi, bf]] = axis, {W: w, H: h} = s, im = ctx.getImageData(0, 0, w, h), d = im.data, N2 = N * N;
    for (let i = 0; i < d.length; i += 4) {
      const r0 = ri[d[i]], g0 = gi[d[i + 1]], b0 = bi[d[i + 2]], fr = rf[d[i]], fg = gf[d[i + 1]], fb = bf[d[i + 2]];
      const base = 3 * (r0 + N * g0 + N2 * b0), dr = 3, dg = 3 * N, db = 3 * N2;
      for (let c = 0; c < 3; c++) {
        const k = base + c;
        const c00 = data[k] + (data[k + dr] - data[k]) * fr, c10 = data[k + dg] + (data[k + dg + dr] - data[k + dg]) * fr;
        const c01 = data[k + db] + (data[k + db + dr] - data[k + db]) * fr, c11 = data[k + db + dg] + (data[k + db + dg + dr] - data[k + db + dg]) * fr;
        const c0 = c00 + (c10 - c00) * fg, c1 = c01 + (c11 - c01) * fg, v = c0 + (c1 - c0) * fb, x = d[i + c] / 255;
        d[i + c] = Math.round(clamp01(x + (v - x) * mix) * 255);
      }
    }
    ctx.putImageData(im, 0, 0);
  }});
})();

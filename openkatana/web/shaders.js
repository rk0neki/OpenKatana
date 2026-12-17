// Shader plugins (openkatana/shaders.py, docs/SHADERS.md): GLSL ES 3.00 fragment shaders drawn in WebGL2, as the
// `local_shader` effect (fx key or layer) or a `shader` transition. Without a GPU the browser runs WebGL on SwiftShader,
// a software renderer, so CPU renders give the same pixels on every run.
window.OpenKatanaShaders = (() => {
  let gl = null, glCanvas = null;
  const programs = new Map();   // src -> Promise<{program, manifest, locations}>
  const VERT = '#version 300 es\nin vec2 a_pos;\nout vec2 v_uv;\nvoid main() { v_uv = a_pos * .5 + .5; gl_Position = vec4(a_pos, 0., 1.); }';
  const GLSL_TYPE = {float: 'float', int: 'int', vec2: 'vec2', color: 'vec3', bool: 'bool'};

  function header(m) {
    const io = m.kind === 'transition' ? 'uniform sampler2D u_from;\nuniform sampler2D u_to;\nuniform float u_progress;\n'
                                       : 'uniform sampler2D u_image;\n';
    const params = Object.entries(m.params ?? {}).map(([k, p]) => `uniform ${GLSL_TYPE[p.type]} p_${k};\n`).join('');
    return '#version 300 es\nprecision highp float;\nprecision highp int;\nin vec2 v_uv;\nout vec4 fragColor;\n' +
           'uniform vec2 u_resolution;\nuniform float u_time;\nuniform int u_frame;\n' + io + params + '#line 1\n';
  }
  function setup(W, H) {
    if (gl && glCanvas.width === W && glCanvas.height === H) return;
    glCanvas = document.createElement('canvas'); glCanvas.width = W; glCanvas.height = H;
    gl = glCanvas.getContext('webgl2', {premultipliedAlpha: false, preserveDrawingBuffer: true, antialias: false, alpha: true});
    if (!gl) throw Error('Shader plugins need WebGL2, which this browser does not provide');
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    for (let unit = 0; unit < 3; unit++) {
      gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
      for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]])
        gl.texParameteri(gl.TEXTURE_2D, k, v);
    }
    programs.clear();
  }
  const fetchText = async path => {
    const r = await fetch('/project/' + path.split('/').map(encodeURIComponent).join('/'));
    if (!r.ok) throw Error(`shader: ${path}: HTTP ${r.status}`);
    return r.text();
  };
  function compile(type, text, src) {
    const s = gl.createShader(type); gl.shaderSource(s, text); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw Error(`shader ${src}: ${gl.getShaderInfoLog(s).trim()}`);
    return s;
  }
  async function build(src) {
    const manifest = JSON.parse(await fetchText(src));
    const dir = src.includes('/') ? src.slice(0, src.lastIndexOf('/') + 1) : '';
    const body = await fetchText(dir + manifest.glsl), program = gl.createProgram();
    gl.attachShader(program, compile(gl.VERTEX_SHADER, VERT, src));
    gl.attachShader(program, compile(gl.FRAGMENT_SHADER, header(manifest) + body, src));
    gl.bindAttribLocation(program, 0, 'a_pos'); gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw Error(`shader ${src}: ${gl.getProgramInfoLog(program).trim()}`);
    const names = ['u_resolution', 'u_time', 'u_frame', 'u_progress', 'u_image', 'u_from', 'u_to', ...Object.keys(manifest.params ?? {}).map(k => 'p_' + k)];
    return {program, manifest, locations: Object.fromEntries(names.map(n => [n, gl.getUniformLocation(program, n)]))};
  }
  // Compiled on first use and kept for the page; a compile error stops the render with the compiler's message.
  function ensure(src, W, H) {
    setup(W, H);
    if (!programs.has(src)) programs.set(src, build(src));
    return programs.get(src);
  }
  function upload(unit, source) {
    gl.activeTexture(gl.TEXTURE0 + unit);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true); gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, source);
  }
  const rgb = v => {   // a validated colour: "#rrggbb", "rgb(...)" or [r, g, b]
    if (Array.isArray(v)) return v.slice(0, 3).map(c => c / 255);
    if (/^#[0-9a-f]{6}$/i.test(v)) return [1, 3, 5].map(i => parseInt(v.slice(i, i + 2), 16) / 255);
    return (String(v).match(/[\d.]+/g) ?? [0, 0, 0]).slice(0, 3).map(c => Number(c) / 255);
  };
  function run(entry, spec, t, frame, progress, units) {
    const {program, manifest, locations: L} = entry, {keyedT} = OpenKatanaLocal.util;
    gl.viewport(0, 0, glCanvas.width, glCanvas.height); gl.useProgram(program);
    gl.uniform2f(L.u_resolution, glCanvas.width, glCanvas.height); gl.uniform1f(L.u_time, t); gl.uniform1i(L.u_frame, frame);
    for (const [name, unit] of Object.entries(units)) gl.uniform1i(L[name], unit);
    if (L.u_progress) gl.uniform1f(L.u_progress, progress);
    for (const [k, p] of Object.entries(manifest.params ?? {})) {
      const v = spec[k] ?? p.default, at = L['p_' + k];
      if (at === null) continue;   // declared but unused: the compiler removed it
      if (p.type === 'float') gl.uniform1f(at, keyedT(v, t, p.default));
      else if (p.type === 'int') gl.uniform1i(at, Math.round(keyedT(v, t, p.default)));
      else if (p.type === 'vec2') gl.uniform2fv(at, keyedT(v, t, p.default));
      else if (p.type === 'color') gl.uniform3fv(at, rgb(v));
      else gl.uniform1i(at, v ? 1 : 0);
    }
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    if (gl.isContextLost()) throw Error('shader: the graphics context was lost');
  }
  // The effect: the picture so far goes in as u_image; the shader's picture is drawn over it at `mix`.
  OpenKatanaLocal.register('local_shader', {order: 69, async draw(ctx, p, s) {
    const t = s.elapsed - (p.at ?? 0); if (t < 0) return;
    const mix = OpenKatanaLocal.util.keyedT(p.mix, t, 1); if (mix <= 0) return;
    const entry = await ensure(p.src, ctx.canvas.width, ctx.canvas.height);
    upload(0, ctx.canvas); run(entry, p, t, s.frame, 0, {u_image: 0});
    ctx.globalAlpha = Math.min(1, mix); ctx.globalCompositeOperation = 'source-over';
    ctx.drawImage(glCanvas, 0, 0);
  }});
  // The transition: u_from is the outgoing shot, u_to the incoming one, u_progress runs 0..1 over the window.
  async function transition(ctx, spec, A, B, p, info) {
    const entry = await ensure(spec.src, info.W, info.H);
    upload(1, A); upload(2, B);
    run(entry, spec, (info.frame - info.w0 + .5) / info.fps, info.frame, p, {u_from: 1, u_to: 2});
    ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.globalAlpha = 1; ctx.globalCompositeOperation = 'copy'; ctx.filter = 'none';
    ctx.drawImage(glCanvas, 0, 0, info.W, info.H); ctx.restore();
  }
  const reset = () => programs.clear();
  return {transition, reset};
})();

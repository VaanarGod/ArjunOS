/* SPDX-License-Identifier: AGPL-3.0-only
 * The 3D knowledge map: a WebGL2 renderer, pointer and keyboard input, and the message bridge to the app.
 *
 * Cheap on purpose:
 *   - nothing is drawn unless something moves (layout settling, camera gliding, a fade); an idle map costs no CPU and no GPU
 *   - notes are sphere impostors and links are screen-space strips, all drawn from two small data textures: a frame uploads positions and states only
 *   - the resolution adapts: if frames get slow the map renders at a lower pixel ratio instead of stuttering
 *   - the app pauses it (setActive(false)) when the window is hidden or another screen is showing
 * Notes come from the user's own files, so a title is never treated as markup: it is only ever drawn onto a canvas.
 * No network access: the page's policy forbids it.
 */
(function () {
  'use strict';
  const C = self.GraphCore;
  const glCanvas = document.getElementById('gl'), lblCanvas = document.getElementById('labels'), note = document.getElementById('note');
  const lctx = lblCanvas.getContext('2d');
  const MAX_PIXELS = 7.5e6, FONT = '12px -apple-system, "SF Pro Text", system-ui, sans-serif', FONT_BOLD = '600 12.5px -apple-system, "SF Pro Text", system-ui, sans-serif';

  function post(type, data) {
    const m = Object.assign({ type }, data || {});
    try { if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.graph) window.webkit.messageHandlers.graph.postMessage(m); else (window.__graphMessages = window.__graphMessages || []).push(m); } catch (e) { /* the app is gone */ }
  }
  const fail = (msg) => { note.textContent = msg; note.style.display = 'block'; post('error', { message: msg }); };

  // ---------------------------------------------------------------- state
  const store = new C.Store(), sim = new C.Simulation(store), cam = new C.Camera();
  const S = {
    w: 1, h: 1, dpr: 1, maxDpr: 2, active: true, wanted: true, ready: false, raf: 0, last: 0, selected: -1, hover: -1, highlight: null, depth: 0, lastHighlightIds: null, selectedId: null,
    opts: { labels: true, autoRotate: false, frozen: false, reduceMotion: false, lowPower: false, adaptive: true }, down: null, pointer: { x: 0, y: 0, inside: false }, pickDirty: false,
    texW: 1, texH: 1, frames: 0, slowStreak: 0, streak: 0, lastFrameAt: 0, layoutPending: false, labelsPlaced: 0, keepAlive: 0, fogNear: 1, fogFar: 2, firstLoad: true, pinch: null,
  };
  let aCur = new Float32Array(0), aTgt = new Float32Array(0), eCur = new Float32Array(0), eTgt = new Float32Array(0), sCur = new Float32Array(0), sTgt = new Float32Array(0);
  let posData = new Float32Array(4), stData = new Float32Array(4);
  const reduce = () => S.opts.reduceMotion;
  const now = () => performance.now();

  // ---------------------------------------------------------------- WebGL
  let gl = null, progNode = null, progEdge = null, texPos = null, texState = null, vaoNode = null, vaoEdge = null, bufNode = null, bufEdge = null, bufCornerNode = null, bufCornerEdge = null, U = {};

  const VS_NODE = `#version 300 es
precision highp float; precision highp int; precision highp sampler2D;
layout(location=0) in vec2 aCorner; layout(location=1) in float aIdx; layout(location=2) in vec3 aColor;
uniform sampler2D uPos; uniform sampler2D uState; uniform int uTexW; uniform mat4 uView; uniform mat4 uProj;
out vec2 vUV; out vec3 vColor; out float vAlpha; out float vEmph; out vec3 vView; out float vR;
void main(){
  int i = int(aIdx); ivec2 tc = ivec2(i % uTexW, i / uTexW);
  vec4 p = texelFetch(uPos, tc, 0); vec4 s = texelFetch(uState, tc, 0);
  if (s.x < 0.004 && s.y < 0.01) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  float r = p.w * s.z; float halo = 1.0 + 0.9 * s.y;
  vec4 vp = uView * vec4(p.xyz, 1.0); vView = vp.xyz; vR = r;
  vp.xy += aCorner * r * halo; gl_Position = uProj * vp;
  vUV = aCorner * halo; vColor = aColor; vAlpha = s.x; vEmph = s.y;
}`;
  const FS_NODE = `#version 300 es
precision highp float;
in vec2 vUV; in vec3 vColor; in float vAlpha; in float vEmph; in vec3 vView; in float vR;
uniform mat4 uProj; uniform float uFogNear; uniform float uFogFar; out vec4 o;
void main(){
  float d = length(vUV);
  float fog = mix(1.0, 0.5, clamp((-vView.z - uFogNear) / max(1.0, uFogFar - uFogNear), 0.0, 1.0));
  if (d <= 1.0) {
    float nz = sqrt(max(0.0, 1.0 - d * d)); vec3 n = vec3(vUV, nz); vec3 L = normalize(vec3(-0.45, 0.6, 0.65));
    float diff = max(dot(n, L), 0.0); float spec = pow(max(dot(reflect(-L, n), vec3(0.0, 0.0, 1.0)), 0.0), 28.0); float rim = pow(1.0 - nz, 2.2);
    vec3 col = vColor * (0.42 + 0.72 * diff) + vec3(0.55) * spec * 0.55 + vColor * rim * 0.35; col = mix(col, vec3(1.0), vEmph * 0.12);
    float fw = fwidth(d); float cover = 1.0 - smoothstep(1.0 - 1.5 * fw, 1.0, d); float a = vAlpha * fog * cover;
    o = vec4(col * a, a);
    float zf = vView.z + nz * vR; float cz = uProj[2][2] * zf + uProj[3][2]; float cw = -zf;
    gl_FragDepth = vAlpha > 0.5 ? clamp((cz / cw) * 0.5 + 0.5, 0.0, 1.0) : 1.0;
  } else {
    float g = vEmph * 0.5 * exp(-(d - 1.0) * 4.0); if (g < 0.004) discard;
    float a = g * max(vAlpha, 0.25) * fog; o = vec4(vColor * a, a); gl_FragDepth = 1.0;
  }
}`;
  const VS_EDGE = `#version 300 es
precision highp float; precision highp int; precision highp sampler2D;
layout(location=0) in vec2 aCorner; layout(location=1) in vec2 aAB; layout(location=2) in float aKind; layout(location=3) in vec3 aColA; layout(location=4) in vec3 aColB;
uniform sampler2D uPos; uniform sampler2D uState; uniform int uTexW; uniform mat4 uVP; uniform vec2 uViewport; uniform float uLineW; uniform float uFogNear; uniform float uFogFar;
out vec3 vColor; out float vAlpha; out float vSide; out float vHalf; out float vCore;
void main(){
  int a = int(aAB.x), b = int(aAB.y);
  ivec2 ta = ivec2(a % uTexW, a / uTexW), tb = ivec2(b % uTexW, b / uTexW);
  vec3 pa = texelFetch(uPos, ta, 0).xyz, pb = texelFetch(uPos, tb, 0).xyz; vec4 sa = texelFetch(uState, ta, 0), sb = texelFetch(uState, tb, 0);
  float al = min(sa.x, sb.x);
  if (al < 0.004) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  vec4 ca = uVP * vec4(pa, 1.0), cb = uVP * vec4(pb, 1.0); float nw = 0.05;
  if (ca.w < nw && cb.w < nw) { gl_Position = vec4(2.0, 2.0, 2.0, 1.0); return; }
  if (ca.w < nw) { ca = mix(ca, cb, (nw - ca.w) / (cb.w - ca.w)); } else if (cb.w < nw) { cb = mix(cb, ca, (nw - cb.w) / (ca.w - cb.w)); }
  vec2 half_ = 0.5 * uViewport; vec2 sA = ca.xy / ca.w * half_, sB = cb.xy / cb.w * half_;
  vec2 dir = sB - sA; float len = length(dir); dir = len > 1e-4 ? dir / len : vec2(1.0, 0.0); vec2 nrm = vec2(-dir.y, dir.x);
  float hl = (max(sa.y, sb.y) >= 0.99 && min(sa.y, sb.y) > 0.2) ? 1.0 : 0.0;
  float core = uLineW * (aKind > 0.5 ? 0.75 : 1.0) * (1.0 + 0.9 * hl) * 0.5; float hw = core + 1.0;
  vec2 pos = mix(sA, sB, aCorner.x) + nrm * aCorner.y * hw; float w = mix(ca.w, cb.w, aCorner.x);
  gl_Position = vec4(pos / half_ * w, mix(ca.z, cb.z, aCorner.x), w);
  vec3 base = mix(aColA, aColB, aCorner.x); vec3 soft = mix(base, vec3(0.78, 0.84, 0.96), 0.5);
  vColor = mix(soft, base * 1.15 + 0.1, hl);
  float fog = mix(1.0, 0.45, clamp((w - uFogNear) / max(1.0, uFogFar - uFogNear), 0.0, 1.0));
  vAlpha = al * fog * mix(aKind > 0.5 ? 0.16 : 0.34, 0.95, hl); vSide = aCorner.y * hw; vHalf = hw; vCore = core;
}`;
  const FS_EDGE = `#version 300 es
precision highp float; in vec3 vColor; in float vAlpha; in float vSide; in float vHalf; in float vCore; out vec4 o;
void main(){ float cover = clamp(vCore + 0.5 - abs(vSide), 0.0, 1.0); float a = vAlpha * cover; if (a < 0.002) discard; o = vec4(vColor * a, a); }`;

  function compile(type, src) { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s); if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error('shader: ' + gl.getShaderInfoLog(s)); return s; }
  function program(vs, fs) { const p = gl.createProgram(); gl.attachShader(p, compile(gl.VERTEX_SHADER, vs)); gl.attachShader(p, compile(gl.FRAGMENT_SHADER, fs)); gl.linkProgram(p); if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error('link: ' + gl.getProgramInfoLog(p)); return p; }
  function uniforms(p, names) { const o = {}; for (const n of names) o[n] = gl.getUniformLocation(p, n); return o; }

  function initGL() {
    gl = glCanvas.getContext('webgl2', { alpha: true, premultipliedAlpha: true, antialias: false, depth: true, powerPreference: 'low-power', preserveDrawingBuffer: false });
    if (!gl) throw new Error('WebGL 2 is not available in this web view.');
    progNode = program(VS_NODE, FS_NODE); progEdge = program(VS_EDGE, FS_EDGE);
    U.node = uniforms(progNode, ['uPos', 'uState', 'uTexW', 'uView', 'uProj', 'uFogNear', 'uFogFar']);
    U.edge = uniforms(progEdge, ['uPos', 'uState', 'uTexW', 'uVP', 'uViewport', 'uLineW', 'uFogNear', 'uFogFar']);
    const mk = () => { const t = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, t); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE); return t; };
    texPos = mk(); texState = mk();
    bufCornerNode = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, bufCornerNode); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    bufCornerEdge = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, bufCornerEdge); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, -1, 1, -1, 0, 1, 1, 1]), gl.STATIC_DRAW);
    bufNode = gl.createBuffer(); bufEdge = gl.createBuffer();
    vaoNode = gl.createVertexArray(); gl.bindVertexArray(vaoNode);
    gl.bindBuffer(gl.ARRAY_BUFFER, bufCornerNode); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, bufNode); gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 1, gl.FLOAT, false, 16, 0); gl.vertexAttribDivisor(1, 1);
    gl.enableVertexAttribArray(2); gl.vertexAttribPointer(2, 3, gl.FLOAT, false, 16, 4); gl.vertexAttribDivisor(2, 1);
    vaoEdge = gl.createVertexArray(); gl.bindVertexArray(vaoEdge);
    gl.bindBuffer(gl.ARRAY_BUFFER, bufCornerEdge); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, bufEdge);
    gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 36, 0); gl.vertexAttribDivisor(1, 1);
    gl.enableVertexAttribArray(2); gl.vertexAttribPointer(2, 1, gl.FLOAT, false, 36, 8); gl.vertexAttribDivisor(2, 1);
    gl.enableVertexAttribArray(3); gl.vertexAttribPointer(3, 3, gl.FLOAT, false, 36, 12); gl.vertexAttribDivisor(3, 1);
    gl.enableVertexAttribArray(4); gl.vertexAttribPointer(4, 3, gl.FLOAT, false, 36, 24); gl.vertexAttribDivisor(4, 1);
    gl.bindVertexArray(null);
  }

  /** (Re)create everything that depends on the data. */
  function uploadGeometry() {
    const n = store.n, m = store.m;
    S.texW = Math.max(1, Math.min(n, 1024)); S.texH = Math.max(1, Math.ceil(n / S.texW));
    posData = new Float32Array(S.texW * S.texH * 4); stData = new Float32Array(S.texW * S.texH * 4);
    for (const t of [texPos, texState]) { gl.bindTexture(gl.TEXTURE_2D, t); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA32F, S.texW, S.texH, 0, gl.RGBA, gl.FLOAT, null); }
    const nb = new Float32Array(n * 4); for (let i = 0; i < n; i++) { nb[i * 4] = i; nb[i * 4 + 1] = store.color[i * 3]; nb[i * 4 + 2] = store.color[i * 3 + 1]; nb[i * 4 + 3] = store.color[i * 3 + 2]; }
    gl.bindBuffer(gl.ARRAY_BUFFER, bufNode); gl.bufferData(gl.ARRAY_BUFFER, nb, gl.STATIC_DRAW);
    const eb = new Float32Array(m * 9);
    for (let e = 0; e < m; e++) { const a = store.ea[e], b = store.eb[e], o = e * 9; eb[o] = a; eb[o + 1] = b; eb[o + 2] = store.ek[e]; for (let k = 0; k < 3; k++) { eb[o + 3 + k] = store.color[a * 3 + k]; eb[o + 6 + k] = store.color[b * 3 + k]; } }
    gl.bindBuffer(gl.ARRAY_BUFFER, bufEdge); gl.bufferData(gl.ARRAY_BUFFER, eb, gl.STATIC_DRAW);
  }

  function uploadState() {
    const n = store.n;
    for (let i = 0; i < n; i++) { const o = i * 4; posData[o] = store.x[i]; posData[o + 1] = store.y[i]; posData[o + 2] = store.z[i]; posData[o + 3] = store.radius[i]; stData[o] = aCur[i]; stData[o + 1] = eCur[i]; stData[o + 2] = sCur[i]; }
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, texPos); gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, S.texW, S.texH, gl.RGBA, gl.FLOAT, posData);
    gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, texState); gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, S.texW, S.texH, gl.RGBA, gl.FLOAT, stData);
  }

  // ---------------------------------------------------------------- sizing
  function resize() {
    const w = Math.max(1, window.innerWidth), h = Math.max(1, window.innerHeight);
    const dpr = Math.max(1, Math.min(S.maxDpr, (window.devicePixelRatio || 1), Math.sqrt(MAX_PIXELS / (w * h))));
    S.w = w; S.h = h; S.dpr = dpr;
    for (const c of [glCanvas, lblCanvas]) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); }
    invalidate();
  }

  // ---------------------------------------------------------------- state targets (what is bright, what is dim)
  function retarget() {
    const n = store.n, focus = S.hover >= 0 ? S.hover : S.selected, nb = focus >= 0 ? store.neighbourhood(focus, 1) : null;
    const dset = S.depth > 0 && S.selected >= 0 ? store.neighbourhood(S.selected, S.depth) : null;
    for (let i = 0; i < n; i++) {
      let a = store.visible[i] ? 1 : 0, e = 0;
      if (a) {
        if (S.highlight) { a = S.highlight.has(i) ? 1 : 0.2; if (S.highlight.has(i)) e = 0.6; }
        else if (nb) { a = nb.has(i) ? 1 : (S.hover >= 0 ? 0.3 : 0.55); if (nb.has(i)) e = 0.5; }
        if (dset && !dset.has(i)) a *= 0.12;
      }
      if (i === S.hover || i === S.selected) e = 1;
      aTgt[i] = a; eTgt[i] = a > 0 ? e : 0; sTgt[i] = (i === S.hover || i === S.selected) ? 1.2 : 1;
    }
    invalidate();
  }

  function stepState(dt, t) {
    const k = reduce() ? 1 : 1 - Math.exp(-dt * 12); let busy = false;
    for (let i = 0; i < store.n; i++) {
      let da = aTgt[i] - aCur[i]; if (Math.abs(da) > 0.004) { aCur[i] += da * k; busy = true; } else aCur[i] = aTgt[i];
      let et = eTgt[i], st = sTgt[i];
      const born = store.born[i];
      if (born > 0 && !reduce()) {                                         // a note that just appeared grows in and glows once
        const age = (t - born) / 1000;
        if (age < 2.6) { busy = true; const g = Math.min(1, age / 0.6); st *= g * (2 - g); et = Math.max(et, Math.pow(1 - age / 2.6, 2) * 0.95); } else store.born[i] = -1;
      }
      const de = et - eCur[i]; if (Math.abs(de) > 0.004) { eCur[i] += de * k; busy = true; } else eCur[i] = et;
      const ds = st - sCur[i]; if (Math.abs(ds) > 0.003) { sCur[i] += ds * k; busy = true; } else sCur[i] = st;
    }
    return busy;
  }

  // ---------------------------------------------------------------- drawing
  let matrices = null;
  function draw() {
    if (!gl || gl.isContextLost()) return;
    const W = glCanvas.width, H = glCanvas.height;
    S.fogNear = Math.max(1, cam.cur.dist - 260); S.fogFar = cam.cur.dist + 520;
    matrices = cam.matrices(S.w, S.h, cam.cur.dist * 6 + 3000);
    gl.viewport(0, 0, W, H); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (!store.n) return;
    uploadState();
    gl.enable(gl.DEPTH_TEST); gl.depthFunc(gl.LESS); gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.useProgram(progNode); gl.uniform1i(U.node.uPos, 0); gl.uniform1i(U.node.uState, 1); gl.uniform1i(U.node.uTexW, S.texW);
    gl.uniformMatrix4fv(U.node.uView, false, matrices.view); gl.uniformMatrix4fv(U.node.uProj, false, matrices.proj); gl.uniform1f(U.node.uFogNear, S.fogNear); gl.uniform1f(U.node.uFogFar, S.fogFar);
    gl.depthMask(true); gl.bindVertexArray(vaoNode); gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, store.n);
    if (store.m) {
      gl.useProgram(progEdge); gl.uniform1i(U.edge.uPos, 0); gl.uniform1i(U.edge.uState, 1); gl.uniform1i(U.edge.uTexW, S.texW);
      gl.uniformMatrix4fv(U.edge.uVP, false, matrices.vp); gl.uniform2f(U.edge.uViewport, W, H); gl.uniform1f(U.edge.uLineW, 1.25 * S.dpr);
      gl.uniform1f(U.edge.uFogNear, S.fogNear); gl.uniform1f(U.edge.uFogFar, S.fogFar);
      gl.depthMask(false); gl.bindVertexArray(vaoEdge); gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, store.m); gl.depthMask(true);
    }
    gl.bindVertexArray(null);
  }

  const widthCache = new Map();
  function measure(t) { let w = widthCache.get(t); if (w === undefined) { w = lctx.measureText(t).width; if (widthCache.size > 3000) widthCache.clear(); widthCache.set(t, w); } return w; }
  const shorten = (t) => (t.length > 30 ? t.slice(0, 29) + '…' : t);

  function drawLabels() {
    const dpr = S.dpr; lctx.setTransform(dpr, 0, 0, dpr, 0, 0); lctx.clearRect(0, 0, S.w, S.h);
    if (!store.n || !matrices) { S.labelsPlaced = 0; return; }
    lctx.font = FONT; lctx.textBaseline = 'top'; lctx.textAlign = 'left';
    const f = S.h / 2 / Math.tan(cam.fov / 2), out = [0, 0, 0], cands = [], vp = matrices.vp, focus = S.hover >= 0 ? S.hover : S.selected;
    const nb = focus >= 0 ? store.neighbourhood(focus, 1) : null; let strongest = 0;
    for (let i = 0; i < store.n; i++) strongest = Math.max(strongest, store.deg[i]);
    const forced = (i) => i === S.hover || i === S.selected || (S.highlight && S.highlight.has(i) && S.highlight.size <= 14);
    for (let i = 0; i < store.n; i++) {
      const isForced = forced(i);
      if (!isForced && (!S.opts.labels || aCur[i] < 0.3 || !store.visible[i])) continue;
      const depth = C.project(vp, store.x[i], store.y[i], store.z[i], S.w, S.h, out); if (depth < 0) continue;
      const rpx = store.radius[i] * f / depth * sCur[i]; if (!isForced && rpx < 2.2) continue;
      const title = store.meta[i].title || store.ids[i];
      cands.push({ i, text: shorten(title), x: out[0], y: out[1], rpx, priority: store.deg[i] * 4 + rpx + (nb && nb.has(i) ? 400 : 0) + (S.highlight && S.highlight.has(i) ? 900 : 0), forced: isForced, a: Math.min(1, aCur[i] * 1.2) });
    }
    const typical = f * 5 / Math.max(1, cam.cur.dist);                                    // how big an ordinary note looks, in pixels
    const budget = S.opts.labels ? Math.round(C.clamp(10 + typical * 1.6, 12, 60)) : 0;       // zoomed out: only the main notes; zoomed in: more
    const placed = C.placeLabels(cands, (t) => measure(t), S.w, S.h, budget);
    S.labelsPlaced = placed.length;
    lctx.lineJoin = 'round'; lctx.lineWidth = 3.4;
    for (const r of placed) {
      const c = r.c, strong = c.i === S.hover || c.i === S.selected; lctx.font = strong ? FONT_BOLD : FONT;
      const x = r.x, y = r.y, a = strong ? 1 : c.a * 0.86;
      lctx.strokeStyle = 'rgba(8,9,14,' + (0.78 * a).toFixed(3) + ')'; lctx.strokeText(c.text, x, y);
      lctx.fillStyle = 'rgba(244,246,252,' + a.toFixed(3) + ')'; lctx.fillText(c.text, x, y);
    }
  }

  // ---------------------------------------------------------------- frame loop (runs only while something moves)
  function invalidate() { if (!S.raf && S.active && S.ready) S.raf = requestAnimationFrame(frame); }

  function frame(ts) {
    S.raf = 0; if (!S.active || !S.ready) return;
    const t = ts || now(); let dt = (t - S.last) / 1000; S.last = t; if (!(dt > 0) || dt > 0.25) dt = 1 / 60;
    let busy = false;
    if (sim.running && !S.opts.frozen) {
      const t0 = now(); let k = 0; const per = sim.alpha > 0.3 ? 3 : 1;
      do { sim.tick(); k++; } while (sim.running && k < per && now() - t0 < 7);
      busy = true; S.layoutPending = true; if (!sim.running) settled();
    }
    if (S.opts.autoRotate && !S.down && !reduce() && !S.opts.lowPower) { cam.goal.yaw += dt * 0.1; busy = true; }
    if (cam.step(dt, reduce())) busy = true;
    if (stepState(dt, t)) busy = true;
    if (S.pickDirty) { S.pickDirty = false; hoverAt(S.pointer.x, S.pointer.y); }
    draw(); drawLabels(); S.frames++;
    // adapt the resolution: slow frames while the map is animating continuously mean the GPU is struggling
    if (S.opts.adaptive && S.streak > 6 && t - S.lastFrameAt > 0) {
      const gap = t - S.lastFrameAt; S.slowStreak = gap > 26 ? S.slowStreak + 1 : Math.max(0, S.slowStreak - 1);
      if (S.slowStreak > 24 && S.maxDpr > 1) { S.maxDpr = Math.max(1, S.maxDpr - 0.25); S.slowStreak = 0; resize(); }
    }
    S.streak = busy || S.down ? S.streak + 1 : 0; S.lastFrameAt = t;
    if (busy || S.down || S.keepAlive > 0) { S.keepAlive = Math.max(0, S.keepAlive - 1); invalidate(); }
  }

  function settled() {                                                 // the layout stopped moving: remember it so reopening the screen is instant
    if (!S.layoutPending) return; S.layoutPending = false;
    const p = {}; for (let i = 0; i < store.n; i++) p[store.ids[i]] = [Math.round(store.x[i] * 10) / 10, Math.round(store.y[i] * 10) / 10, Math.round(store.z[i] * 10) / 10];
    post('layout', { version: store.version, positions: p });
  }

  // ---------------------------------------------------------------- data
  function load(data, positions) {
    try {
      const old = { ids: store.ids, a: aCur, e: eCur, s: sCur }, oldIdx = new Map(old.ids.map((id, i) => [id, i]));
      const r = store.load(data, positions || null, now()), n = store.n;
      aCur = new Float32Array(n); aTgt = new Float32Array(n); eCur = new Float32Array(n); eTgt = new Float32Array(n); sCur = new Float32Array(n); sTgt = new Float32Array(n);
      for (let i = 0; i < n; i++) { const j = oldIdx.get(store.ids[i]); if (j !== undefined) { aCur[i] = old.a[j]; eCur[i] = old.e[j]; sCur[i] = old.s[j]; } else { aCur[i] = 0; sCur[i] = 1; } }
      sim.dirty = true; uploadGeometry();
      S.hover = -1; S.selected = S.selectedId != null && store.idx.has(S.selectedId) ? store.idx.get(S.selectedId) : -1;
      if (S.selected < 0 && S.selectedId != null) { S.selectedId = null; post('select', { id: null }); }
      S.highlight = S.lastHighlightIds ? new Set(S.lastHighlightIds.map(id => store.idx.get(id)).filter(i => i !== undefined)) : null;
      note.style.display = 'none'; retarget();
      if (S.firstLoad || !oldIdx.size) {
        S.firstLoad = false; const cached = positions && positions.constructor === Object && Object.keys(positions).length >= n * 0.9;
        if (!cached) { sim.heat(1); sim.warm(reduce() ? 900 : 220, reduce() ? 600 : 160, now); } else sim.heat(0.03);
        for (let i = 0; i < n; i++) aCur[i] = reduce() ? aTgt[i] : 0;
        fitView(true);
      } else sim.heat(r.added ? 0.45 : r.removed ? 0.25 : 0.04);
      S.layoutPending = true; S.keepAlive = 2; invalidate();
      return { nodes: n, edges: store.m, added: r.added, removed: r.removed };
    } catch (e) { fail('The map could not be drawn: ' + (e && e.message || e)); return null; }
  }

  function fitView(instant) {
    const { center, radius, count } = store.centroidRadius(0.95); if (!count) return;
    cam.set(cam.fit(center, radius, S.w, S.h, 1.0), !!instant || reduce()); invalidate();
  }

  // ---------------------------------------------------------------- picking, hover, selection
  function hoverAt(px, py) {
    if (!S.pointer.inside || S.down) return;
    const i = matrices ? C.pick(store, matrices.vp, S.w, S.h, px, py, cam.fov, 5, (k) => aCur[k]) : -1;
    if (i !== S.hover) { S.hover = i; lblCanvas.style.cursor = i >= 0 ? 'pointer' : 'grab'; retarget(); }
  }
  function select(i, notify) {
    S.selected = i; S.selectedId = i >= 0 ? store.ids[i] : null; retarget();
    if (notify) post('select', { id: S.selectedId });
  }
  function flyTo(i, closer) {
    if (i < 0) return; const d = closer ? Math.min(cam.goal.dist, Math.max(110, store.radius[i] * 14)) : cam.goal.dist;
    cam.set({ tx: store.x[i], ty: store.y[i], tz: store.z[i], dist: d }, reduce()); invalidate();
  }

  // ---------------------------------------------------------------- input
  const rect = () => lblCanvas.getBoundingClientRect();
  const local = (e) => { const r = rect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
  lblCanvas.addEventListener('contextmenu', (e) => e.preventDefault());
  lblCanvas.addEventListener('pointerdown', (e) => {
    lblCanvas.setPointerCapture(e.pointerId); lblCanvas.focus({ preventScroll: true }); const p = local(e);
    const panning = e.button === 2 || e.button === 1 || e.shiftKey || e.altKey || e.metaKey;
    const hit = !panning && e.button === 0 && matrices ? C.pick(store, matrices.vp, S.w, S.h, p.x, p.y, cam.fov, 5, (k) => aCur[k]) : -1;
    S.down = { x: p.x, y: p.y, lx: p.x, ly: p.y, moved: false, mode: panning ? 'pan' : hit >= 0 ? 'node' : 'orbit', node: hit, t: now() };
    lblCanvas.style.cursor = 'grabbing'; S.hover = hit >= 0 ? hit : -1; retarget(); invalidate();
  });
  lblCanvas.addEventListener('pointermove', (e) => {
    const p = local(e); S.pointer.x = p.x; S.pointer.y = p.y; S.pointer.inside = true; const d = S.down;
    if (!d) { S.pickDirty = true; invalidate(); return; }
    const dx = p.x - d.lx, dy = p.y - d.ly; d.lx = p.x; d.ly = p.y;
    if (!d.moved && Math.hypot(p.x - d.x, p.y - d.y) > 4) { d.moved = true; if (d.mode === 'node') { store.fixed[d.node] = 1; sim.alphaTarget = 0.22; sim.heat(0.3); } }
    if (!d.moved) return;
    if (d.mode === 'orbit') cam.orbit(dx, dy); else if (d.mode === 'pan') cam.pan(dx, dy, S.h);
    else if (d.mode === 'node' && matrices) {                       // move the note in the plane facing the camera
      const b = cam.basis(), eye = matrices.eye, i = d.node, depth = Math.hypot(store.x[i] - eye[0], store.y[i] - eye[1], store.z[i] - eye[2]), s = 2 * Math.tan(cam.fov / 2) * depth / S.h;
      store.x[i] += (b.rx * dx - b.ux * dy) * s; store.y[i] += (b.ry * dx - b.uy * dy) * s; store.z[i] += (b.rz * dx - b.uz * dy) * s;
    }
    invalidate();
  });
  function endDrag(e, cancelled) {
    const d = S.down; if (!d) return; S.down = null; try { lblCanvas.releasePointerCapture(e.pointerId); } catch (_) { /* already released */ }
    if (d.mode === 'node') { store.fixed[d.node] = 0; sim.alphaTarget = 0; if (d.moved) sim.heat(0.12); }
    if (!cancelled && !d.moved) {
      if (d.mode === 'node') select(d.node, true);
      else if (d.mode === 'orbit' && S.selected >= 0) select(-1, true);
    }
    lblCanvas.style.cursor = 'grab'; S.pickDirty = true; S.keepAlive = 2; invalidate();
  }
  lblCanvas.addEventListener('pointerup', (e) => endDrag(e, false));
  lblCanvas.addEventListener('pointercancel', (e) => endDrag(e, true));
  lblCanvas.addEventListener('pointerleave', () => { S.pointer.inside = false; if (!S.down && S.hover >= 0) { S.hover = -1; retarget(); } });
  lblCanvas.addEventListener('dblclick', (e) => { const p = local(e); const i = matrices ? C.pick(store, matrices.vp, S.w, S.h, p.x, p.y, cam.fov, 5, (k) => aCur[k]) : -1; if (i >= 0) { select(i, true); flyTo(i, true); } else fitView(false); });
  lblCanvas.addEventListener('wheel', (e) => {
    e.preventDefault(); let dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY; dy = Math.max(-240, Math.min(240, dy));
    cam.zoom(Math.exp(dy * (e.ctrlKey ? 0.012 : 0.0016))); invalidate();
  }, { passive: false });
  lblCanvas.addEventListener('gesturestart', (e) => { e.preventDefault(); S.pinch = cam.goal.dist; });          // trackpad pinch in WebKit
  lblCanvas.addEventListener('gesturechange', (e) => { e.preventDefault(); if (S.pinch) { cam.goal.dist = C.clamp(S.pinch / Math.max(0.1, e.scale), cam.minDist, cam.maxDist); invalidate(); } });
  lblCanvas.addEventListener('gestureend', (e) => { e.preventDefault(); S.pinch = null; });
  lblCanvas.addEventListener('keydown', (e) => {
    const k = e.key; let used = true;
    if (k === 'ArrowLeft') cam.pan(60, 0, S.h); else if (k === 'ArrowRight') cam.pan(-60, 0, S.h); else if (k === 'ArrowUp') cam.pan(0, 60, S.h); else if (k === 'ArrowDown') cam.pan(0, -60, S.h);
    else if (k === '+' || k === '=') cam.zoom(0.8); else if (k === '-' || k === '_') cam.zoom(1.25); else if (k === '0' || k === 'f' || k === 'F') fitView(false);
    else if (k === 'Escape') { if (S.selected >= 0) select(-1, true); } else if (k === '/') post('focusSearch'); else used = false;
    if (used) { e.preventDefault(); invalidate(); }
  });

  /** Running = the app wants it AND the page is visible. Either one can stop it; neither can start it against the other's wish. */
  function applyActive() {
    const on = S.wanted && !document.hidden; if (on === S.active) return; S.active = on;
    if (on) { S.last = now(); S.keepAlive = 2; invalidate(); } else if (S.raf) { cancelAnimationFrame(S.raf); S.raf = 0; }
  }

  // ---------------------------------------------------------------- the API the app calls
  const App = {
    load,
    setFilter(f) { const shown = store.applyFilter(f); sim.dirty = true; if (S.selected >= 0 && !store.visible[S.selected]) select(-1, true); sim.heat(0.35); retarget(); S.layoutPending = true; return shown; },
    setHighlight(ids) { S.lastHighlightIds = ids && ids.length ? ids.slice() : null; S.highlight = S.lastHighlightIds ? new Set(S.lastHighlightIds.map(id => store.idx.get(id)).filter(i => i !== undefined)) : null; retarget(); },
    select(id, o) { const i = id == null ? -1 : (store.idx.has(id) ? store.idx.get(id) : -1); select(i, false); if (i >= 0 && o && o.fly) flyTo(i, !!o.closer); },
    setDepth(n) { S.depth = Math.max(0, Math.min(4, n | 0)); retarget(); },
    setOptions(o) { Object.assign(S.opts, o || {}); if (S.opts.lowPower) S.maxDpr = Math.min(S.maxDpr, 1.5); if (o && 'frozen' in o && !o.frozen && sim.running) invalidate(); invalidate(); },
    setInsets(i) { Object.assign(cam.insets, { l: 0, r: 0, t: 0, b: 0 }, i || {}); invalidate(); },
    resetView() { fitView(false); },
    zoom(f) { cam.zoom(f); invalidate(); },
    setActive(on) { S.wanted = !!on; applyActive(); },
    debug() { return { nodes: store.n, edges: store.m, shown: store.shown, frames: S.frames, dpr: S.dpr, maxDpr: S.maxDpr, alpha: sim.alpha, running: sim.running, labels: S.labelsPlaced, selected: S.selectedId, hover: S.hover >= 0 ? store.ids[S.hover] : null, dist: cam.cur.dist, scheduled: !!S.raf, active: S.active }; },
    screenOf(id) { const i = store.idx.get(id); if (i === undefined || !matrices) return null; const o = [0, 0, 0]; const d = C.project(matrices.vp, store.x[i], store.y[i], store.z[i], S.w, S.h, o); return d < 0 ? null : { x: o[0], y: o[1], r: store.radius[i] * (S.h / 2 / Math.tan(cam.fov / 2)) / d }; },
    tick(n) { for (let k = 0; k < (n || 1); k++) sim.tick(); invalidate(); },
  };
  window.GraphApp = App;

  // ---------------------------------------------------------------- start
  try { initGL(); } catch (e) { fail(String(e && e.message || e)); return; }
  glCanvas.addEventListener('webglcontextlost', (e) => { e.preventDefault(); S.ready = false; post('contextlost'); });
  glCanvas.addEventListener('webglcontextrestored', () => { try { initGL(); uploadGeometry(); S.ready = true; invalidate(); post('contextrestored'); } catch (err) { fail('The graphics context could not be restored.'); } });
  window.addEventListener('resize', resize);
  document.addEventListener('visibilitychange', applyActive);
  resize(); S.ready = true; S.last = now();
  post('ready', { webgl: gl.getParameter(gl.VERSION) });
})();

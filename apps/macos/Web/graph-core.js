/* SPDX-License-Identifier: AGPL-3.0-only
 * The logic of the knowledge map, with no DOM and no WebGL, so every rule can be tested in Node:
 *   Store       the nodes and links, kept between updates (a node that is still there keeps its place), filters, neighbourhoods
 *   Simulation  a 3D force layout (links pull, notes push apart through a Barnes-Hut octree, folders gently cluster)
 *   Camera      an orbit camera with smoothing, pan, zoom, fit, and a view offset so the map stays centred beside a side panel
 *   picking, label placement
 * It never touches the network or the page. Text comes in as data and only ever leaves as data.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.GraphCore = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  // ---------------------------------------------------------------- small helpers
  function hash32(s) { let h = 2166136261 >>> 0; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619) >>> 0; } return h >>> 0; }
  function rng(seed) { let a = seed >>> 0; return function () { a = (a + 0x6D2B79F5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }
  function hexRgb(hex) { const m = /^#?([0-9a-f]{6})$/i.exec(hex || ''); const n = m ? parseInt(m[1], 16) : 0x9AA3B5; return [(n >> 16 & 255) / 255, (n >> 8 & 255) / 255, (n & 255) / 255]; }
  function clamp(v, a, b) { return v < a ? a : v > b ? b : v; }

  // ---------------------------------------------------------------- Store
  const NODE_BASE = 2.5, NODE_PER_LOG = 1.15, INDEX_RADIUS = 7;

  class Store {
    constructor() { this.n = 0; this.ids = []; this.idx = new Map(); this.version = ''; this.categories = []; this.catIndex = new Map(); this.meta = []; this.m = 0; this.ea = new Int32Array(0); this.eb = new Int32Array(0); this.ek = new Uint8Array(0); this._allocate(0); this.filter = defaultFilter(); }

    _allocate(n) {
      this.x = new Float32Array(n); this.y = new Float32Array(n); this.z = new Float32Array(n);
      this.vx = new Float32Array(n); this.vy = new Float32Array(n); this.vz = new Float32Array(n);
      this.fixed = new Uint8Array(n); this.radius = new Float32Array(n); this.deg = new Int32Array(n); this.cat = new Int16Array(n); this.color = new Float32Array(n * 3);
      this.visible = new Uint8Array(n); this.born = new Float64Array(n);
    }

    /** Replace the data. Nodes that are still present keep their position; new ones start beside their neighbours. Returns {added, removed, kept}. */
    load(data, positions, now) {
      const prev = { ids: this.ids, idx: this.idx, x: this.x, y: this.y, z: this.z, vx: this.vx, vy: this.vy, vz: this.vz, born: this.born };
      const nodes = data.nodes || [], n = nodes.length;
      this.n = n; this.ids = nodes.map(d => d.id); this.idx = new Map(); this.ids.forEach((id, i) => this.idx.set(id, i));
      this.meta = nodes; this.version = data.version || ''; this.categories = (data.categories || []).slice();
      this.catIndex = new Map(); this.categories.forEach((c, i) => this.catIndex.set(c.name, i));
      this._allocate(n);
      const catRgb = this.categories.map(c => hexRgb(c.color));
      this.anchors = anchorsFor(this.categories.length);
      let added = 0, kept = 0;
      const pending = [];
      for (let i = 0; i < n; i++) {
        const d = nodes[i], ci = this.catIndex.has(d.category) ? this.catIndex.get(d.category) : 0;
        this.cat[i] = ci; const c = catRgb[ci] || [0.6, 0.64, 0.7]; this.color[i * 3] = c[0]; this.color[i * 3 + 1] = c[1]; this.color[i * 3 + 2] = c[2];
        const j = prev.idx.get(d.id), cached = positions && positions[d.id];
        if (j !== undefined) { this.x[i] = prev.x[j]; this.y[i] = prev.y[j]; this.z[i] = prev.z[j]; this.vx[i] = prev.vx[j]; this.vy[i] = prev.vy[j]; this.vz[i] = prev.vz[j]; this.born[i] = prev.born[j]; kept++; }
        else if (cached && cached.length === 3) { this.x[i] = cached[0]; this.y[i] = cached[1]; this.z[i] = cached[2]; this.born[i] = -1; kept++; }
        else { pending.push(i); this.born[i] = (prev.ids.length || positions) ? (now || 0) : -1; added++; }      // the very first load is not "new": nothing pulses
      }
      // edges
      const edges = data.edges || [];
      let m = 0; for (const e of edges) if (e[0] >= 0 && e[0] < n && e[1] >= 0 && e[1] < n && e[0] !== e[1]) m++;
      this.m = m; this.ea = new Int32Array(m); this.eb = new Int32Array(m); this.ek = new Uint8Array(m);
      let k = 0; this.deg.fill(0);
      for (const e of edges) if (e[0] >= 0 && e[0] < n && e[1] >= 0 && e[1] < n && e[0] !== e[1]) { this.ea[k] = e[0]; this.eb[k] = e[1]; this.ek[k] = e[2] ? 1 : 0; if (!e[2]) { this.deg[e[0]]++; this.deg[e[1]]++; } k++; }
      this._adjacency();
      for (let i = 0; i < n; i++) this.radius[i] = nodes[i].role === 'index' ? INDEX_RADIUS : NODE_BASE + NODE_PER_LOG * Math.log2(1 + this.deg[i]);
      // place new nodes: beside the mean of neighbours that already have a place, else near the folder's anchor
      const placed = new Uint8Array(n); for (let i = 0; i < n; i++) placed[i] = prev.idx.has(this.ids[i]) || (positions && positions[this.ids[i]]) ? 1 : 0;
      for (const i of pending) {
        const r = rng(hash32(this.ids[i])); let sx = 0, sy = 0, sz = 0, c = 0;
        for (let q = this.adjStart[i]; q < this.adjStart[i + 1]; q++) { const j = this.adjNode[q]; if (placed[j]) { sx += this.x[j]; sy += this.y[j]; sz += this.z[j]; c++; } }
        const jit = c ? 10 : 30;
        if (c) { this.x[i] = sx / c; this.y[i] = sy / c; this.z[i] = sz / c; }
        else { const a = this.anchors[this.cat[i]] || [0, 0, 0]; this.x[i] = a[0]; this.y[i] = a[1]; this.z[i] = a[2]; }
        this.x[i] += (r() - 0.5) * 2 * jit; this.y[i] += (r() - 0.5) * 2 * jit; this.z[i] += (r() - 0.5) * 2 * jit;
      }
      this.applyFilter(this.filter);
      return { added, removed: prev.ids.filter(id => !this.idx.has(id)).length, kept };
    }

    _adjacency() {
      const n = this.n, start = new Int32Array(n + 1);
      for (let e = 0; e < this.m; e++) { start[this.ea[e] + 1]++; start[this.eb[e] + 1]++; }
      for (let i = 0; i < n; i++) start[i + 1] += start[i];
      const fill = start.slice(0, n), node = new Int32Array(start[n]), kind = new Uint8Array(start[n]);
      for (let e = 0; e < this.m; e++) { const a = this.ea[e], b = this.eb[e]; node[fill[a]] = b; kind[fill[a]++] = this.ek[e]; node[fill[b]] = a; kind[fill[b]++] = this.ek[e]; }
      this.adjStart = start; this.adjNode = node; this.adjKind = kind;
    }

    /** Which notes are on the map. Filters hide; they never delete. */
    applyFilter(f) {
      this.filter = f = Object.assign(defaultFilter(), f || {});
      const hidden = new Set(f.hiddenCategories), tags = new Set((f.tags || []).map(t => String(t).toLowerCase()));
      let shown = 0;
      for (let i = 0; i < this.n; i++) {
        const d = this.meta[i]; let ok = !hidden.has(d.category);
        if (ok && tags.size) ok = (d.tags || []).some(t => tags.has(String(t).toLowerCase()));
        if (ok && f.origin !== 'all') ok = d.origin === f.origin;
        if (ok && d.role === 'index') ok = !!f.indexLinks;                       // the table of contents only means something when its links are shown
        else if (ok && !f.orphans && this.deg[i] === 0) ok = false;
        this.visible[i] = ok ? 1 : 0; if (ok) shown++;
      }
      this.shown = shown; return shown;
    }
    edgeVisible(e) { return !!(this.visible[this.ea[e]] && this.visible[this.eb[e]] && (!this.ek[e] || this.filter.indexLinks)); }

    /** Notes within `depth` links of `i` (the index's table-of-contents links only count when they are shown). Map of node -> distance. */
    neighbourhood(i, depth) {
      const dist = new Map([[i, 0]]); let frontier = [i];
      for (let d = 1; d <= depth && frontier.length; d++) {
        const next = [];
        for (const a of frontier) for (let q = this.adjStart[a]; q < this.adjStart[a + 1]; q++) {
          if (this.adjKind[q] && !this.filter.indexLinks) continue;
          const b = this.adjNode[q]; if (!dist.has(b)) { dist.set(b, d); next.push(b); }
        }
        frontier = next;
      }
      return dist;
    }

    centroidRadius(percentile) {
      let cx = 0, cy = 0, cz = 0, c = 0;
      for (let i = 0; i < this.n; i++) if (this.visible[i]) { cx += this.x[i]; cy += this.y[i]; cz += this.z[i]; c++; }
      if (!c) return { center: [0, 0, 0], radius: 100, count: 0 };
      cx /= c; cy /= c; cz /= c;
      const d = []; for (let i = 0; i < this.n; i++) if (this.visible[i]) d.push(Math.hypot(this.x[i] - cx, this.y[i] - cy, this.z[i] - cz) + this.radius[i]);
      d.sort((a, b) => a - b);
      return { center: [cx, cy, cz], radius: Math.max(30, d[Math.min(d.length - 1, Math.floor(d.length * (percentile || 0.96)))] || 30), count: c };
    }
  }

  function defaultFilter() { return { hiddenCategories: [], tags: [], origin: 'all', orphans: true, indexLinks: false }; }

  /** Evenly spread points on a sphere, one per folder, so each kind of note settles in its own region. */
  function anchorsFor(k) {
    const out = [], R = 40 + 18 * Math.sqrt(Math.max(1, k)), g = Math.PI * (3 - Math.sqrt(5));
    for (let i = 0; i < k; i++) { if (k === 1) { out.push([0, 0, 0]); continue; } const y = 1 - (i / (k - 1)) * 2, r = Math.sqrt(Math.max(0, 1 - y * y)), t = g * i; out.push([Math.cos(t) * r * R, y * R, Math.sin(t) * r * R]); }
    return out;
  }

  // ---------------------------------------------------------------- Octree (Barnes-Hut)
  class Octree {
    constructor() { this._grow(256); this.count = 0; }
    _grow(cap) {
      const F = (a) => { const b = new Float32Array(cap); if (a) b.set(a); return b; };
      this.cx = F(this.cx); this.cy = F(this.cy); this.cz = F(this.cz); this.hs = F(this.hs); this.mx = F(this.mx); this.my = F(this.my); this.mz = F(this.mz); this.m = F(this.m);
      const leaf = new Int32Array(cap); if (this.leaf) leaf.set(this.leaf); this.leaf = leaf;
      const kids = new Int32Array(cap * 8); if (this.kids) kids.set(this.kids); this.kids = kids; this.cap = cap;
    }
    _cell(cx, cy, cz, hs) {
      if (this.count >= this.cap) this._grow(this.cap * 2);
      const c = this.count++; this.cx[c] = cx; this.cy[c] = cy; this.cz[c] = cz; this.hs[c] = hs; this.mx[c] = this.my[c] = this.mz[c] = this.m[c] = 0; this.leaf[c] = -1; this.kids.fill(-1, c * 8, c * 8 + 8); return c;
    }
    /** Build over the listed nodes. `w` is each node's push strength. */
    build(x, y, z, w, list) {
      this.count = 0;
      let x0 = Infinity, y0 = Infinity, z0 = Infinity, x1 = -Infinity, y1 = -Infinity, z1 = -Infinity;
      for (let q = 0; q < list.length; q++) { const i = list[q]; if (x[i] < x0) x0 = x[i]; if (x[i] > x1) x1 = x[i]; if (y[i] < y0) y0 = y[i]; if (y[i] > y1) y1 = y[i]; if (z[i] < z0) z0 = z[i]; if (z[i] > z1) z1 = z[i]; }
      if (!list.length) { this._cell(0, 0, 0, 1); return; }
      this._cell((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2, Math.max(x1 - x0, y1 - y0, z1 - z0) / 2 + 1);
      for (let q = 0; q < list.length; q++) this._insert(list[q], x, y, z, w);
    }
    _insert(i, X, Y, Z, W) {
      const px = X[i], py = Y[i], pz = Z[i], wi = W[i]; let c = 0;
      for (let depth = 0; ; depth++) {
        const empty = this.m[c] === 0;
        this.m[c] += wi; this.mx[c] += px * wi; this.my[c] += py * wi; this.mz[c] += pz * wi;
        if (empty) { this.leaf[c] = i; return; }
        if (this.leaf[c] >= 0 || this.leaf[c] === -2) {
          const j = this.leaf[c];
          if (j === -2 || depth >= 28 || (X[j] === px && Y[j] === py && Z[j] === pz)) { this.leaf[c] = -2; return; }     // coincident points: one lump
          this.leaf[c] = -1;
          const o = this._octant(c, X[j], Y[j], Z[j]), ch = this._child(c, o);
          this.m[ch] += W[j]; this.mx[ch] += X[j] * W[j]; this.my[ch] += Y[j] * W[j]; this.mz[ch] += Z[j] * W[j]; this.leaf[ch] = j;
        }
        c = this._child(c, this._octant(c, px, py, pz));
      }
    }
    _octant(c, x, y, z) { return (x > this.cx[c] ? 1 : 0) | (y > this.cy[c] ? 2 : 0) | (z > this.cz[c] ? 4 : 0); }
    _child(c, o) {
      let ch = this.kids[c * 8 + o]; if (ch !== -1) return ch;
      const h = this.hs[c] / 2; ch = this._cell(this.cx[c] + ((o & 1) ? h : -h), this.cy[c] + ((o & 2) ? h : -h), this.cz[c] + ((o & 4) ? h : -h), h);
      this.kids[c * 8 + o] = ch; return ch;
    }
    /** Accumulate the push on node i into out[0..2] (a vector pointing AWAY from the others, size ~ strength / distance). */
    force(i, x, y, z, theta2, maxD2, out, stack) {
      const xi = x[i], yi = y[i], zi = z[i]; let sx = 0, sy = 0, sz = 0, sp = 0; stack[sp++] = 0;
      while (sp) {
        const c = stack[--sp], mass = this.m[c]; if (mass === 0) continue;
        const lf = this.leaf[c];
        if (lf === i) continue;
        const dx = this.mx[c] / mass - xi, dy = this.my[c] / mass - yi, dz = this.mz[c] / mass - zi; let d2 = dx * dx + dy * dy + dz * dz;
        const size = this.hs[c] * 2;
        if (lf !== -1 || size * size < theta2 * d2) {
          if (d2 > maxD2) continue;
          if (lf === -2 && d2 < 1e-6) continue;
          if (d2 < 1) d2 = 1;
          const k = mass / d2; sx -= dx * k; sy -= dy * k; sz -= dz * k;
        } else { const b = c * 8; for (let o = 0; o < 8; o++) { const ch = this.kids[b + o]; if (ch !== -1) stack[sp++] = ch; } }
      }
      out[0] = sx; out[1] = sy; out[2] = sz;
    }
  }

  // ---------------------------------------------------------------- Simulation
  const SIM_DEFAULTS = { linkDistance: 52, indexDistance: 110, repel: 70, gravity: 0.03, cluster: 0.035, theta: 0.9, maxDistance: 420, velocityDecay: 0.58, alphaDecay: 1 - Math.pow(0.001, 1 / 300), alphaMin: 0.0015 };

  class Simulation {
    constructor(store, opts) { this.s = store; this.o = Object.assign({}, SIM_DEFAULTS, opts || {}); this.alpha = 0; this.alphaTarget = 0; this.tree = new Octree(); this.out = new Float32Array(3); this.stack = new Int32Array(4096); this.list = new Int32Array(0); this.w = new Float32Array(0); this.dirty = true; }
    get running() { return this.alpha >= this.o.alphaMin || this.alphaTarget > 0; }
    heat(a) { this.alpha = Math.max(this.alpha, a); }
    refresh() {                                                   // after the data or the filter changed
      const s = this.s, list = []; for (let i = 0; i < s.n; i++) if (s.visible[i]) list.push(i);
      this.list = Int32Array.from(list); this.w = new Float32Array(s.n);
      for (let i = 0; i < s.n; i++) this.w[i] = this.o.repel * (1 + 0.12 * Math.sqrt(s.deg[i])) * (s.meta[i] && s.meta[i].role === 'index' ? 2 : 1);
      this.dirty = false;
    }
    tick() {
      const s = this.s, o = this.o; if (this.dirty) this.refresh();
      this.alpha += (this.alphaTarget - this.alpha) * o.alphaDecay;
      const A = this.alpha, list = this.list, L = list.length, x = s.x, y = s.y, z = s.z, vx = s.vx, vy = s.vy, vz = s.vz;
      // links
      for (let e = 0; e < s.m; e++) {
        if (!s.edgeVisible(e)) continue;
        const a = s.ea[e], b = s.eb[e], idx = s.ek[e], da = Math.max(1, s.deg[a]), db = Math.max(1, s.deg[b]);
        let dx = x[b] + vx[b] - x[a] - vx[a], dy = y[b] + vy[b] - y[a] - vy[a], dz = z[b] + vz[b] - z[a] - vz[a];
        let l = Math.sqrt(dx * dx + dy * dy + dz * dz) || 1e-6;
        const str = (idx ? 0.12 : 1) / Math.min(da, db), k = (l - (idx ? o.indexDistance : o.linkDistance)) / l * A * str;
        dx *= k; dy *= k; dz *= k; const bias = da / (da + db);
        vx[b] -= dx * bias; vy[b] -= dy * bias; vz[b] -= dz * bias; vx[a] += dx * (1 - bias); vy[a] += dy * (1 - bias); vz[a] += dz * (1 - bias);
      }
      // push apart
      const theta2 = o.theta * o.theta, maxD2 = o.maxDistance * o.maxDistance, out = this.out;
      if (L > 500) {
        this.tree.build(x, y, z, this.w, list);
        for (let q = 0; q < L; q++) { const i = list[q]; this.tree.force(i, x, y, z, theta2, maxD2, out, this.stack); vx[i] += out[0] * A; vy[i] += out[1] * A; vz[i] += out[2] * A; }
      } else {
        for (let q = 0; q < L; q++) {
          const i = list[q]; let fx = 0, fy = 0, fz = 0;
          for (let r = 0; r < L; r++) {
            if (r === q) continue; const j = list[r]; const dx = x[j] - x[i], dy = y[j] - y[i], dz = z[j] - z[i]; let d2 = dx * dx + dy * dy + dz * dz;
            if (d2 > maxD2) continue; if (d2 < 1) { if (d2 < 1e-9) continue; d2 = 1; }
            const k = this.w[j] / d2; fx -= dx * k; fy -= dy * k; fz -= dz * k;
          }
          vx[i] += fx * A; vy[i] += fy * A; vz[i] += fz * A;
        }
      }
      // gravity toward the middle, and each folder toward its own region
      const an = s.anchors, g = o.gravity * A, cl = o.cluster * A;
      for (let q = 0; q < L; q++) {
        const i = list[q], a = an[s.cat[i]] || an[0] || [0, 0, 0];
        vx[i] -= x[i] * g; vy[i] -= y[i] * g; vz[i] -= z[i] * g;
        vx[i] += (a[0] - x[i]) * cl; vy[i] += (a[1] - y[i]) * cl; vz[i] += (a[2] - z[i]) * cl;
      }
      // move
      const keep = 1 - o.velocityDecay;
      for (let q = 0; q < L; q++) { const i = list[q]; if (s.fixed[i]) { vx[i] = vy[i] = vz[i] = 0; continue; } vx[i] *= keep; vy[i] *= keep; vz[i] *= keep; x[i] += vx[i]; y[i] += vy[i]; z[i] += vz[i]; }
      return this.running;
    }
    /** Run ticks until settled or out of time. Used before the first picture, so the map does not open as a tangle. */
    warm(maxMs, maxTicks, now) {
      const t0 = now(); let n = 0;
      while (this.running && n < maxTicks && now() - t0 < maxMs) { this.tick(); n++; }
      return n;
    }
  }

  // ---------------------------------------------------------------- matrices (column-major, like WebGL)
  function perspective(fovY, aspect, near, far) { const f = 1 / Math.tan(fovY / 2), nf = 1 / (near - far); return new Float32Array([f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) * nf, -1, 0, 0, 2 * far * near * nf, 0]); }
  function lookAt(e, c, up) {
    let zx = e[0] - c[0], zy = e[1] - c[1], zz = e[2] - c[2], zl = Math.hypot(zx, zy, zz) || 1; zx /= zl; zy /= zl; zz /= zl;
    let xx = up[1] * zz - up[2] * zy, xy = up[2] * zx - up[0] * zz, xz = up[0] * zy - up[1] * zx; const xl = Math.hypot(xx, xy, xz) || 1; xx /= xl; xy /= xl; xz /= xl;
    const yx = zy * xz - zz * xy, yy = zz * xx - zx * xz, yz = zx * xy - zy * xx;
    return new Float32Array([xx, yx, zx, 0, xy, yy, zy, 0, xz, yz, zz, 0, -(xx * e[0] + xy * e[1] + xz * e[2]), -(yx * e[0] + yy * e[1] + yz * e[2]), -(zx * e[0] + zy * e[1] + zz * e[2]), 1]);
  }
  function mul(a, b) { const o = new Float32Array(16); for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) { let s = 0; for (let k = 0; k < 4; k++) s += a[k * 4 + r] * b[c * 4 + k]; o[c * 4 + r] = s; } return o; }

  /** Map a world point to pixels. Returns the view depth (>0 in front of the camera) or -1 when it is behind it. out = [px, py, ndcZ]. */
  function project(vp, x, y, z, w, h, out) {
    const cw = vp[3] * x + vp[7] * y + vp[11] * z + vp[15]; if (cw <= 1e-6) return -1;
    const cx = vp[0] * x + vp[4] * y + vp[8] * z + vp[12], cy = vp[1] * x + vp[5] * y + vp[9] * z + vp[13], cz = vp[2] * x + vp[6] * y + vp[10] * z + vp[14];
    out[0] = (cx / cw * 0.5 + 0.5) * w; out[1] = (1 - (cy / cw * 0.5 + 0.5)) * h; out[2] = cz / cw; return cw;
  }

  // ---------------------------------------------------------------- Camera
  class Camera {
    constructor() { this.fov = 50 * Math.PI / 180; this.cur = { yaw: 0.7, pitch: 0.32, dist: 420, tx: 0, ty: 0, tz: 0 }; this.goal = Object.assign({}, this.cur); this.insets = { l: 0, r: 0, t: 0, b: 0 }; this.minDist = 18; this.maxDist = 6000; this.rate = 11; }
    set(goal, instant) { Object.assign(this.goal, goal); this.goal.dist = clamp(this.goal.dist, this.minDist, this.maxDist); this.goal.pitch = clamp(this.goal.pitch, -1.5, 1.5); if (instant) Object.assign(this.cur, this.goal); }
    orbit(dxPx, dyPx) { this.goal.yaw -= dxPx * 0.0065; this.goal.pitch = clamp(this.goal.pitch + dyPx * 0.0065, -1.5, 1.5); }
    zoom(factor) { this.goal.dist = clamp(this.goal.dist * factor, this.minDist, this.maxDist); }
    pan(dxPx, dyPx, h) {                                                       // the map follows the pointer: drag right, the map moves right
      const s = 2 * Math.tan(this.fov / 2) * this.cur.dist / h, c = this.basis();
      this.goal.tx -= (c.rx * dxPx - c.ux * dyPx) * s; this.goal.ty -= (c.ry * dxPx - c.uy * dyPx) * s; this.goal.tz -= (c.rz * dxPx - c.uz * dyPx) * s;
    }
    basis() {
      const q = this.cur, cp = Math.cos(q.pitch), sp = Math.sin(q.pitch), cy = Math.cos(q.yaw), sy = Math.sin(q.yaw);
      const fx = -cp * sy, fy = -sp, fz = -cp * cy;                              // forward (from the eye to the target)
      let rx = -fz, ry = 0, rz = fx; const rl = Math.hypot(rx, rz) || 1; rx /= rl; rz /= rl;
      return { rx, ry, rz, ux: ry * fz - rz * fy, uy: rz * fx - rx * fz, uz: rx * fy - ry * fx, fx, fy, fz };
    }
    eye() { const q = this.cur, cp = Math.cos(q.pitch); return [q.tx + q.dist * cp * Math.sin(q.yaw), q.ty + q.dist * Math.sin(q.pitch), q.tz + q.dist * cp * Math.cos(q.yaw)]; }
    /** One animation step. Returns true while the camera is still moving. */
    step(dt, instant) {
      const k = instant ? 1 : 1 - Math.exp(-dt * this.rate); let moving = false;
      for (const key of ['yaw', 'pitch', 'dist', 'tx', 'ty', 'tz']) {
        const d = this.goal[key] - this.cur[key], eps = key === 'dist' ? 0.01 * this.cur.dist : key === 'yaw' || key === 'pitch' ? 1e-4 : 0.01;
        if (Math.abs(d) > eps) { this.cur[key] += d * k; moving = true; } else this.cur[key] = this.goal[key];
      }
      return moving;
    }
    near() { return Math.max(0.5, this.cur.dist * 0.02); }
    matrices(w, h, far) {
      const q = this.cur, e = this.eye(), view = lookAt(e, [q.tx, q.ty, q.tz], [0, 1, 0]);
      const proj = perspective(this.fov, w / h, this.near(), far || this.cur.dist * 8 + 2000), I = this.insets;
      proj[8] = -(I.l - I.r) / w; proj[9] = -(I.b - I.t) / h;                    // move the vanishing point so the map is centred in what is left uncovered
      return { view, proj, vp: mul(proj, view), eye: e };
    }
    /** The view that shows a sphere (centre, radius) entirely inside the part of a w x h screen that no panel covers. */
    fit(center, radius, w, h, margin) {
      const I = this.insets, uw = Math.max(80, w - I.l - I.r), uh = Math.max(80, h - I.t - I.b), t = Math.tan(this.fov / 2);
      const half = Math.atan(Math.min(t * uh / h, t * uw / h));                // the narrower of the usable height and width decides
      return { tx: center[0], ty: center[1], tz: center[2], dist: radius * (margin || 1.1) / Math.sin(half) };
    }
  }

  // ---------------------------------------------------------------- picking and labels
  /** The front-most visible note under (px, py), or -1. `slack` makes small notes easier to hit. */
  function pick(store, vp, w, h, px, py, fov, slack, alphaOf) {
    const out = [0, 0, 0], f = h / 2 / Math.tan(fov / 2); let best = -1, bestDepth = Infinity, bestD2 = Infinity;
    for (let i = 0; i < store.n; i++) {
      if (!store.visible[i] || (alphaOf && alphaOf(i) < 0.05)) continue;
      const depth = project(vp, store.x[i], store.y[i], store.z[i], w, h, out); if (depth < 0) continue;
      const r = store.radius[i] * f / depth + slack, dx = out[0] - px, dy = out[1] - py, d2 = dx * dx + dy * dy;
      if (d2 > r * r) continue;
      if (depth < bestDepth - 1e-3 || (Math.abs(depth - bestDepth) <= 1e-3 && d2 < bestD2)) { best = i; bestDepth = depth; bestD2 = d2; }
    }
    return best;
  }

  /** Greedy label placement: forced labels first, then by priority; a label that would overlap one already placed is skipped. */
  function placeLabels(cands, measure, w, h, max) {
    const placed = [], grid = new Map(), cell = 64;
    const key = (cx, cy) => cx * 4096 + cy;
    const hit = (r) => { for (let gx = Math.floor(r.x / cell); gx <= Math.floor((r.x + r.w) / cell); gx++) for (let gy = Math.floor(r.y / cell); gy <= Math.floor((r.y + r.h) / cell); gy++) { const l = grid.get(key(gx, gy)); if (l) for (const o of l) if (r.x < o.x + o.w && r.x + r.w > o.x && r.y < o.y + o.h && r.y + r.h > o.y) return true; } return false; };
    const add = (r) => { for (let gx = Math.floor(r.x / cell); gx <= Math.floor((r.x + r.w) / cell); gx++) for (let gy = Math.floor(r.y / cell); gy <= Math.floor((r.y + r.h) / cell); gy++) { const k = key(gx, gy); (grid.get(k) || grid.set(k, []).get(k)).push(r); } };
    const order = cands.slice().sort((a, b) => (b.forced ? 1 : 0) - (a.forced ? 1 : 0) || b.priority - a.priority);
    for (const c of order) {
      if (placed.length >= max && !c.forced) break;
      const tw = measure(c.text), r = { x: c.x - tw / 2, y: c.y + c.rpx + 3, w: tw, h: 15, c };
      if (r.x + r.w < 0 || r.x > w || r.y + r.h < 0 || r.y > h) continue;
      if (!c.forced && hit(r)) continue;
      add(r); placed.push(r);
    }
    return placed;
  }

  return { Store, Simulation, Octree, Camera, SIM_DEFAULTS, anchorsFor, defaultFilter, project, pick, placeLabels, perspective, lookAt, mul, hash32, rng, hexRgb, clamp };
});

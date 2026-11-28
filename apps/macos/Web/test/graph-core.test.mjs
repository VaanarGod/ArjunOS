// Tests for graph-core.js: the simulation, camera, picking, filters and label placement behind the 3D knowledge map.
// The file is loaded as plain script text, exactly as the page loads it (no module system, no DOM).
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

const src = fs.readFileSync(new URL('../graph-core.js', import.meta.url), 'utf8');
export const G = new Function('self', src + '\n;return self.GraphCore;')({});
const { Store, Simulation, Octree, Camera, project, pick, placeLabels } = G;

const CATS = [{ name: 'Overview', count: 1, color: '#E8ECF4' }, { name: 'People', count: 0, color: '#5AA9FF' }, { name: 'Timeline', count: 0, color: '#6FD3E0' }];
function ring(n, extra = {}) {                                   // n people, each in two months, plus an index note linking to all
  const nodes = [{ id: 'README.md', title: 'README', category: 'Overview', tags: [], origin: 'arjunos', role: 'index', degree: 0 }], edges = [];
  for (let i = 0; i < n; i++) nodes.push({ id: `People/p${i}.md`, title: `p${i}`, category: 'People', tags: i % 2 ? ['a'] : [], origin: i % 3 ? 'arjunos' : 'yours', role: 'note', degree: 0 });
  const months = Math.max(2, Math.ceil(n / 4));
  for (let m = 0; m < months; m++) nodes.push({ id: `Timeline/m${m}.md`, title: `m${m}`, category: 'Timeline', tags: [], origin: 'arjunos', role: 'note', degree: 0 });
  for (let i = 0; i < n; i++) { edges.push([1 + i, 1 + n + (i % months), 0]); edges.push([1 + i, 1 + n + ((i + 1) % months), 0]); edges.push([0, 1 + i, 1]); }
  return { version: 'v' + n, nodes, edges, categories: CATS, ...extra };
}
const now = () => Number(process.hrtime.bigint() / 1000n) / 1000;

// ---------------------------------------------------------------- store
test('store: degrees ignore index links, radius grows with degree, index note is large', () => {
  const s = new Store(); s.load(ring(8), null, 0);
  assert.equal(s.n, 1 + 8 + 2);
  assert.equal(s.deg[0], 0);                                      // README: only index links
  assert.equal(s.deg[1], 2);
  assert.ok(s.radius[0] > s.radius[1] && s.radius[s.idx.get('Timeline/m0.md')] > s.radius[1]);
  assert.equal(s.m, 8 * 3);
});

test('store: reload keeps positions of notes that are still there and places new notes beside their neighbours', () => {
  const s = new Store(); s.load(ring(8), null, 0);
  for (let i = 0; i < s.n; i++) { s.x[i] = i * 10; s.y[i] = -i * 5; s.z[i] = 7; }
  const before = new Map(s.ids.map((id, i) => [id, [s.x[i], s.y[i], s.z[i]]]));
  const d = ring(8); d.version = 'v2';
  d.nodes.push({ id: 'People/new.md', title: 'new', category: 'People', tags: [], origin: 'yours', role: 'note', degree: 0 });
  d.edges.push([d.nodes.length - 1, 1 + 8, 0]);                   // links to the first month
  const r = s.load(d, null, 5);
  assert.deepEqual([r.added, r.removed], [1, 0]);
  for (const [id, p] of before) { const i = s.idx.get(id); assert.deepEqual([s.x[i], s.y[i], s.z[i]], p, id); }
  const ni = s.idx.get('People/new.md'), mi = s.idx.get('Timeline/m0.md');
  assert.ok(Math.hypot(s.x[ni] - s.x[mi], s.y[ni] - s.y[mi], s.z[ni] - s.z[mi]) < 25, 'starts near the note it links to');
  assert.equal(s.born[ni], 5);                                    // it will pulse once
  const d3 = ring(8); d3.nodes.splice(2, 1); d3.edges = d3.edges.filter(e => e[0] !== 2 && e[1] !== 2).map(e => e.map((v, k) => k < 2 && v > 2 ? v - 1 : v));
  assert.equal(s.load(d3, null, 6).removed, 2);                   // the new note and p1 are gone
});

test('store: the very first load is not "new" (nothing pulses), cached positions are used', () => {
  const s = new Store(); s.load(ring(4), { 'People/p0.md': [1, 2, 3] }, 9);
  assert.deepEqual([s.x[s.idx.get('People/p0.md')], s.y[s.idx.get('People/p0.md')], s.z[s.idx.get('People/p0.md')]], [1, 2, 3]);
  assert.ok([...s.born].every(b => b === -1 || b === 9));
});

test('store: invalid edges are ignored instead of crashing', () => {
  const s = new Store(); const d = ring(3); d.edges.push([99, 0, 0], [-1, 2, 0], [2, 2, 0], [1]);
  assert.doesNotThrow(() => s.load(d, null, 0)); assert.equal(s.m, 3 * 3);
});

test('filters hide categories, tags, origins and orphans; the index note shows only with its links', () => {
  const s = new Store(); const d = ring(6); d.nodes.push({ id: 'Loose.md', title: 'Loose', category: 'Loose notes', tags: [], origin: 'yours', role: 'note', degree: 0 }); s.load(d, null, 0);
  const vis = () => s.ids.filter((_, i) => s.visible[i]);
  assert.equal(vis().includes('README.md'), false);               // index links are off by default
  s.applyFilter({ indexLinks: true }); assert.ok(vis().includes('README.md'));
  s.applyFilter({ hiddenCategories: ['People'] }); assert.ok(vis().every(id => !id.startsWith('People/')));
  s.applyFilter({ tags: ['A'] }); assert.deepEqual(vis().filter(id => id.startsWith('People/')).sort(), ['People/p1.md', 'People/p3.md', 'People/p5.md']);
  s.applyFilter({ origin: 'yours' }); assert.ok(vis().every(id => s.meta[s.idx.get(id)].origin === 'yours'));
  s.applyFilter({ orphans: false }); assert.equal(vis().includes('Loose.md'), false);
  s.applyFilter({ orphans: true }); assert.ok(vis().includes('Loose.md'));
  assert.equal(s.edgeVisible(0), true); s.applyFilter({ hiddenCategories: ['Timeline'] }); assert.equal(s.edgeVisible(0), false);
});

test('neighbourhood: breadth-first by depth, index links excluded unless shown', () => {
  const s = new Store(); s.load(ring(8), null, 0);
  const p0 = s.idx.get('People/p0.md');
  const d1 = s.neighbourhood(p0, 1); assert.equal(d1.size, 3);       // itself and two months
  assert.ok(!d1.has(0));                                            // README is not a neighbour while index links are hidden
  assert.ok(s.neighbourhood(p0, 2).size > 3);
  s.applyFilter({ indexLinks: true }); assert.ok(s.neighbourhood(p0, 1).has(0));
});

// ---------------------------------------------------------------- octree and simulation
function randomCloud(n, seed) { const r = G.rng(seed); const x = new Float32Array(n), y = new Float32Array(n), z = new Float32Array(n), w = new Float32Array(n); for (let i = 0; i < n; i++) { x[i] = (r() - .5) * 400; y[i] = (r() - .5) * 400; z[i] = (r() - .5) * 400; w[i] = 20 + r() * 20; } return { x, y, z, w }; }
function brute(c, i, maxD2) { let fx = 0, fy = 0, fz = 0; for (let j = 0; j < c.x.length; j++) { if (j === i) continue; const dx = c.x[j] - c.x[i], dy = c.y[j] - c.y[i], dz = c.z[j] - c.z[i]; let d2 = dx * dx + dy * dy + dz * dz; if (d2 > maxD2) continue; if (d2 < 1) d2 = 1; const k = c.w[j] / d2; fx -= dx * k; fy -= dy * k; fz -= dz * k; } return [fx, fy, fz]; }

test('octree: Barnes-Hut forces agree with brute force', () => {
  const n = 1200, c = randomCloud(n, 7), t = new Octree(), list = Int32Array.from({ length: n }, (_, i) => i), out = new Float32Array(3), stack = new Int32Array(4096);
  t.build(c.x, c.y, c.z, c.w, list);
  let errSum = 0, magSum = 0;
  for (let i = 0; i < n; i += 7) { t.force(i, c.x, c.y, c.z, 0.81, 1e12, out, stack); const b = brute(c, i, 1e12); errSum += Math.hypot(out[0] - b[0], out[1] - b[1], out[2] - b[2]); magSum += Math.hypot(...b); }
  assert.ok(errSum / magSum < 0.08, `relative error ${errSum / magSum}`);
});

test('octree: coincident points do not hang or crash; every point is counted', () => {
  const n = 50, x = new Float32Array(n).fill(5), y = new Float32Array(n).fill(5), z = new Float32Array(n).fill(5), w = new Float32Array(n).fill(1), t = new Octree();
  t.build(x, y, z, w, Int32Array.from({ length: n }, (_, i) => i)); assert.equal(t.m[0], n);
  const out = new Float32Array(3); t.force(0, x, y, z, 0.81, 1e9, out, new Int32Array(4096)); assert.ok(Number.isFinite(out[0] + out[1] + out[2]));
});

test('simulation: settles, stays finite, is deterministic, and keeps linked notes closer than unlinked ones', () => {
  const run = () => { const s = new Store(); s.load(ring(40), null, 0); const sim = new Simulation(s); sim.heat(1); let t = 0; while (sim.running && t < 2000) { sim.tick(); t++; } return { s, t }; };
  const a = run(), b = run();
  assert.ok(a.t > 100 && a.t < 1500, 'ticks ' + a.t);
  for (let i = 0; i < a.s.n; i++) { assert.ok(Number.isFinite(a.s.x[i] + a.s.y[i] + a.s.z[i])); assert.equal(a.s.x[i], b.s.x[i]); }
  const s = a.s; let linked = 0, lc = 0, all = 0, ac = 0;
  for (let e = 0; e < s.m; e++) if (!s.ek[e]) { linked += Math.hypot(s.x[s.ea[e]] - s.x[s.eb[e]], s.y[s.ea[e]] - s.y[s.eb[e]], s.z[s.ea[e]] - s.z[s.eb[e]]); lc++; }
  for (let i = 1; i < s.n; i += 3) for (let j = i + 1; j < s.n; j += 5) { all += Math.hypot(s.x[i] - s.x[j], s.y[i] - s.y[j], s.z[i] - s.z[j]); ac++; }
  assert.ok(linked / lc < 0.7 * all / ac, `linked ${linked / lc} vs average ${all / ac}`);
  const R = s.centroidRadius(1).radius; assert.ok(R < 500, 'radius ' + R);
});

test('simulation: no notes overlap once it has settled', () => {
  const s = new Store(); s.load(ring(60), null, 0); const sim = new Simulation(s); sim.heat(1); while (sim.running) sim.tick();
  let worst = Infinity; for (let i = 0; i < s.n; i++) for (let j = i + 1; j < s.n; j++) worst = Math.min(worst, Math.hypot(s.x[i] - s.x[j], s.y[i] - s.y[j], s.z[i] - s.z[j]) - s.radius[i] - s.radius[j]);
  assert.ok(worst > -2, 'closest surfaces overlap by ' + (-worst));
});

test('simulation: uses the octree above 500 notes and still finishes quickly', () => {
  const nodes = [], edges = []; for (let i = 0; i < 1500; i++) { nodes.push({ id: 'n' + i, title: 'n' + i, category: i % 2 ? 'People' : 'Timeline', tags: [], origin: 'arjunos', role: 'note' }); if (i > 2) edges.push([i, (i * 7919) % i, 0]); }
  const s = new Store(); s.load({ version: 'big', nodes, edges, categories: CATS }, null, 0); const sim = new Simulation(s); sim.heat(1);
  const t0 = now(); let t = 0; while (sim.running && t < 400) { sim.tick(); t++; } const per = (now() - t0) / t;
  assert.ok(Number.isFinite(s.x[100])); assert.ok(per < 12, `${per.toFixed(2)} ms per tick for 1500 notes`);
});

test('simulation: hidden notes stay put and take no part; a pinned note stays where it is put', () => {
  const s = new Store(); s.load(ring(10), null, 0); const sim = new Simulation(s); sim.heat(1); for (let i = 0; i < 100; i++) sim.tick();
  s.applyFilter({ hiddenCategories: ['Timeline'] }); sim.dirty = true;
  const m0 = s.idx.get('Timeline/m0.md'), at = [s.x[m0], s.y[m0], s.z[m0]], p = s.idx.get('People/p0.md');
  s.fixed[p] = 1; s.x[p] = 500; s.y[p] = 0; s.z[p] = 0; sim.heat(0.5); for (let i = 0; i < 50; i++) sim.tick();
  assert.deepEqual([s.x[m0], s.y[m0], s.z[m0]], at); assert.equal(s.x[p], 500);
});

test('simulation: idle means idle (alpha falls below the threshold and tick work stops being needed)', () => {
  const s = new Store(); s.load(ring(6), null, 0); const sim = new Simulation(s); assert.equal(sim.running, false);
  sim.heat(0.3); assert.equal(sim.running, true); let t = 0; while (sim.running && t < 1500) { sim.tick(); t++; } assert.equal(sim.running, false);
});

// ---------------------------------------------------------------- camera and picking
const W = 1000, H = 700;
test('camera: the target projects to the middle of the screen; a view offset moves it clear of a side panel', () => {
  const c = new Camera(); c.set({ tx: 10, ty: -5, tz: 3, dist: 300, yaw: 1, pitch: 0.4 }, true);
  const o = [0, 0, 0]; let m = c.matrices(W, H); assert.ok(project(m.vp, 10, -5, 3, W, H, o) > 0);
  assert.ok(Math.abs(o[0] - W / 2) < 0.5 && Math.abs(o[1] - H / 2) < 0.5);
  c.insets = { l: 0, r: 380, t: 0, b: 0 }; m = c.matrices(W, H); project(m.vp, 10, -5, 3, W, H, o);
  assert.ok(Math.abs(o[0] - (W - 380) / 2) < 0.5 && Math.abs(o[1] - H / 2) < 0.5, `centre at ${o[0]},${o[1]}`);
  c.insets = { l: 100, r: 0, t: 50, b: 0 }; m = c.matrices(W, H); project(m.vp, 10, -5, 3, W, H, o);
  assert.ok(Math.abs(o[0] - (W + 100) / 2) < 0.5 && Math.abs(o[1] - (H + 50) / 2) < 0.5);
});

test('camera: points behind the camera do not project; orbit, zoom and pan move the goal and the camera follows smoothly', () => {
  const c = new Camera(); c.set({ tx: 0, ty: 0, tz: 0, dist: 100, yaw: 0, pitch: 0 }, true);
  assert.equal(project(c.matrices(W, H).vp, 0, 0, 500, W, H, [0, 0, 0]), -1);
  c.orbit(100, 0); assert.ok(c.goal.yaw < 0 && c.cur.yaw === 0); c.zoom(0.5); assert.equal(c.goal.dist, 50);
  let steps = 0; while (c.step(1 / 60) && steps < 600) steps++; assert.ok(steps > 5 && steps < 300); assert.equal(c.cur.yaw, c.goal.yaw);
  c.zoom(1e-9); assert.equal(c.goal.dist, c.minDist); c.zoom(1e9); assert.equal(c.goal.dist, c.maxDist);
  c.orbit(0, 1e6); assert.ok(c.goal.pitch <= 1.5);
});

test('camera: dragging right moves the map right (pan follows the pointer)', () => {
  const c = new Camera(); c.set({ tx: 0, ty: 0, tz: 0, dist: 200, yaw: 0.8, pitch: 0.3 }, true);
  const o = [0, 0, 0], before = c.matrices(W, H); project(before.vp, 0, 0, 0, W, H, o); const x0 = o[0], y0 = o[1];
  c.pan(50, 20, H); c.step(1, true); project(c.matrices(W, H).vp, 0, 0, 0, W, H, o);
  assert.ok(Math.abs(o[0] - (x0 + 50)) < 1.5 && Math.abs(o[1] - (y0 + 20)) < 1.5, `moved to ${o[0] - x0},${o[1] - y0}`);
});

test('fit: a fitted view shows the whole map inside the screen', () => {
  const s = new Store(); s.load(ring(50), null, 0); const sim = new Simulation(s); sim.heat(1); while (sim.running) sim.tick();
  const { center, radius } = s.centroidRadius(1), c = new Camera(); c.set(c.fit(center, radius, W, H), true);
  const m = c.matrices(W, H), o = [0, 0, 0];
  for (let i = 0; i < s.n; i++) { if (!s.visible[i]) continue; assert.ok(project(m.vp, s.x[i], s.y[i], s.z[i], W, H, o) > 0); assert.ok(o[0] > 0 && o[0] < W && o[1] > 0 && o[1] < H, `${s.ids[i]} off screen at ${o}`); }
});

test('fit: also fits in a narrow window and beside a side panel', () => {
  const s = new Store(); s.load(ring(50), null, 0); const sim = new Simulation(s); sim.heat(1); while (sim.running) sim.tick();
  const { center, radius } = s.centroidRadius(1), o = [0, 0, 0];
  for (const [w, h, ins] of [[500, 800, { l: 0, r: 0, t: 0, b: 0 }], [1000, 700, { l: 0, r: 380, t: 60, b: 0 }]]) {
    const c = new Camera(); c.insets = ins; c.set(c.fit(center, radius, w, h), true); const m = c.matrices(w, h);
    for (let i = 0; i < s.n; i++) { assert.ok(project(m.vp, s.x[i], s.y[i], s.z[i], w, h, o) > 0); assert.ok(o[0] >= ins.l - 1 && o[0] <= w - ins.r + 1 && o[1] >= ins.t - 1 && o[1] <= h - ins.b + 1, `${s.ids[i]} outside the free area at ${o[0] | 0},${o[1] | 0} in ${w}x${h}`); }
  }
});

test('pick: the front-most note wins, hidden and faded notes cannot be hit, small notes get slack', () => {
  const s = new Store(); s.load({ version: 'p', categories: CATS, nodes: [{ id: 'a', category: 'People', role: 'note', tags: [] }, { id: 'b', category: 'People', role: 'note', tags: [] }, { id: 'c', category: 'People', role: 'note', tags: [] }], edges: [[0, 1, 0], [1, 2, 0]] }, null, 0);
  s.x.set([0, 0, 200]); s.y.set([0, 0, 0]); s.z.set([0, 50, 0]);     // b is directly in front of a
  const c = new Camera(); c.set({ tx: 0, ty: 0, tz: 0, dist: 300, yaw: 0, pitch: 0 }, true); const m = c.matrices(W, H);
  assert.equal(pick(s, m.vp, W, H, W / 2, H / 2, c.fov, 0), 1);
  assert.equal(pick(s, m.vp, W, H, W / 2, H / 2, c.fov, 0, i => (i === 1 ? 0 : 1)), 0);       // b faded out: a is under it
  s.visible[1] = 0; assert.equal(pick(s, m.vp, W, H, W / 2, H / 2, c.fov, 0), 0);
  assert.equal(pick(s, m.vp, W, H, 5, 5, c.fov, 0), -1);
  const o = [0, 0, 0]; project(m.vp, 200, 0, 0, W, H, o); assert.equal(pick(s, m.vp, W, H, o[0] + 9, o[1], c.fov, 12), 2); assert.equal(pick(s, m.vp, W, H, o[0] + 60, o[1], c.fov, 12), -1);
});

// ---------------------------------------------------------------- labels
test('labels: forced labels always appear, important ones win, overlapping ones are dropped, the count is capped', () => {
  const measure = t => t.length * 6.5;
  const cands = [{ text: 'Selected', x: 300, y: 300, rpx: 8, priority: 0, forced: true }, { text: 'Overlaps', x: 305, y: 300, rpx: 8, priority: 99 }, { text: 'Hub', x: 500, y: 300, rpx: 8, priority: 50 },
    { text: 'Hub too', x: 502, y: 302, rpx: 8, priority: 10 }, { text: 'Offscreen', x: -500, y: 10, rpx: 5, priority: 80 }];
  const names = placeLabels(cands, measure, W, H, 10).map(r => r.c.text);
  assert.deepEqual(names.sort(), ['Hub', 'Selected']);
  const many = Array.from({ length: 200 }, (_, i) => ({ text: 'n' + i, x: (i % 20) * 50 + 20, y: Math.floor(i / 20) * 60 + 20, rpx: 4, priority: i }));
  assert.equal(placeLabels(many, measure, W, H, 30).length, 30);
});

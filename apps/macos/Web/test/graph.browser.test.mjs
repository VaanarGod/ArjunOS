// The knowledge map in a REAL browser with REAL WebGL 2 (headless Chromium, software GL): shaders compile, pixels are drawn, clicks hit the right note,
// the page goes idle, and hostile note titles stay inert. Needs `puppeteer-core`, `@sparticuz/chromium` and `pngjs`; without them these tests are SKIPPED, not failed.
//   npm install --no-save puppeteer-core @sparticuz/chromium pngjs && npm run test:browser
import test, { before, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { fileURLToPath } from 'node:url';

let puppeteer, chromium, PNG, why = '';
try { puppeteer = (await import('puppeteer-core')).default; chromium = (await import('@sparticuz/chromium')).default; PNG = (await import('pngjs')).PNG; } catch (e) { why = 'puppeteer-core, @sparticuz/chromium or pngjs is not installed'; }
const skip = why || false;
const WEB = fileURLToPath(new URL('..', import.meta.url));
const DATA = JSON.parse(fs.readFileSync(new URL('./fixtures/graph.json', import.meta.url), 'utf8'));
let browser;

before(async () => {
  if (skip) return;
  browser = await puppeteer.launch({ executablePath: await chromium.executablePath(), headless: 'shell',
    args: [...chromium.args, '--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist', '--no-sandbox', '--allow-file-access-from-files'] });
});
after(async () => { if (browser) await browser.close(); });

async function open(opts = {}) {
  const { w = 1100, h = 720 } = opts, page = await browser.newPage(); await page.setViewport({ width: w, height: h, deviceScaleFactor: 1 });
  const errors = []; page.on('console', m => { if (m.type() === 'error' || m.type() === 'warning') errors.push(m.text()); }); page.on('pageerror', e => errors.push('PAGEERROR ' + e.message));
  await page.goto('file://' + WEB + 'graph.html'); await page.evaluate(() => { document.documentElement.style.background = '#0a0a0c'; GraphApp.setOptions({ adaptive: false }); });
  return { page, errors };
}
const settle = (page, ms = 30000) => page.waitForFunction(() => { const d = GraphApp.debug(); return !d.running && !d.scheduled; }, { timeout: ms });
const messages = (page) => page.evaluate(() => window.__graphMessages || []);
const dbg = (page) => page.evaluate(() => GraphApp.debug());
const at = (page, id) => page.evaluate((i) => GraphApp.screenOf(i), id);
async function loaded(opts, data = DATA) { const o = await open(opts); await o.page.evaluate((d) => GraphApp.load(d, null), data); await settle(o.page); return o; }
async function pixels(page) { const png = PNG.sync.read(await page.screenshot()); let lit = 0; for (let i = 0; i < png.data.length; i += 4) if (png.data[i] + png.data[i + 1] + png.data[i + 2] > 60) lit++; return { lit, total: png.width * png.height }; }
const nodeById = (id) => DATA.nodes.find(n => n.id === id);

test('starts, compiles its shaders, draws pixels and reports ready', { skip }, async () => {
  const { page, errors } = await open();
  assert.equal((await messages(page)).find(m => m.type === 'ready').webgl.startsWith('WebGL 2'), true);
  await page.evaluate((d) => GraphApp.load(d, null), DATA); await settle(page);
  const d = await dbg(page); assert.equal(d.nodes, 102); assert.ok(d.edges > 300);
  const p = await pixels(page); assert.ok(p.lit / p.total > 0.01 && p.lit / p.total < 0.5, `lit fraction ${p.lit / p.total}`);
  assert.deepEqual(errors, []); await page.close();
});

test('goes completely idle once the layout has settled, and sends the layout once', { skip }, async () => {
  const { page } = await loaded(); const f1 = (await dbg(page)).frames; await new Promise(r => setTimeout(r, 900)); const d = await dbg(page);
  assert.equal(d.frames, f1, 'no frames while nothing moves'); assert.equal(d.scheduled, false);
  const lay = (await messages(page)).filter(m => m.type === 'layout'); assert.equal(lay.length, 1); assert.equal(Object.keys(lay[0].positions).length, 102);
  await page.close();
});

test('hovering highlights a note; clicking selects it and tells the app; clicking empty space clears it', { skip }, async () => {
  const { page } = await loaded(); const id = 'People/Alex Rivera.md'; const s = await at(page, id); assert.ok(s && s.r > 2);
  await page.mouse.move(s.x, s.y); await page.waitForFunction((i) => GraphApp.debug().hover === i, {}, id); await settle(page);
  await page.mouse.click(s.x, s.y); await new Promise(r => setTimeout(r, 120));
  assert.deepEqual((await messages(page)).filter(m => m.type === 'select').pop(), { type: 'select', id }); assert.equal((await dbg(page)).selected, id);
  await page.mouse.move(2, 2); await page.mouse.click(2, 2); await new Promise(r => setTimeout(r, 120));
  assert.deepEqual((await messages(page)).filter(m => m.type === 'select').pop(), { type: 'select', id: null }); await page.close();
});

test('dragging empty space orbits; the wheel zooms; shift-drag pans; double-click flies to a note; the map goes idle again', { skip }, async () => {
  const { page } = await loaded(); const id = 'Groups/Book club.md'; const before = await at(page, id), d0 = (await dbg(page)).dist;
  await page.mouse.move(40, 40); await page.mouse.down(); await page.mouse.move(240, 90, { steps: 8 }); await page.mouse.up(); await settle(page);
  const orbit = await at(page, id); assert.ok(Math.hypot(orbit.x - before.x, orbit.y - before.y) > 20, 'the note moved on screen after orbiting');
  await page.mouse.move(550, 360); await page.mouse.wheel({ deltaY: -400 }); await settle(page); assert.ok((await dbg(page)).dist < d0 * 0.8, 'zoomed in');
  const p0 = await at(page, id); await page.keyboard.down('Shift'); await page.mouse.move(100, 400); await page.mouse.down(); await page.mouse.move(180, 400, { steps: 5 }); await page.mouse.up(); await page.keyboard.up('Shift'); await settle(page);
  const p1 = await at(page, id); assert.ok(p1.x - p0.x > 45 && p1.x - p0.x < 100 && Math.abs(p1.y - p0.y) < 12, `moved with the pointer by ${p1.x - p0.x}px (perspective: distant notes move a little less)`);
  const s = await at(page, id); await page.mouse.move(s.x, s.y); await page.waitForFunction(() => GraphApp.debug().hover !== null); const front = (await dbg(page)).hover;   // whichever note is in front there wins
  await page.mouse.click(s.x, s.y, { count: 2 }); await settle(page); assert.equal((await messages(page)).filter(m => m.type === 'select').pop().id, front);
  const c = await at(page, front); assert.ok(Math.abs(c.x - 550) < 40 && Math.abs(c.y - 360) < 40, `centred at ${c.x | 0},${c.y | 0}`); await page.close();
});

test('dragging a note moves it and the layout settles around it', { skip }, async () => {
  const { page } = await loaded(); const id = 'People/Alex Rivera.md', s = await at(page, id);
  await page.mouse.move(s.x, s.y); await page.mouse.down(); await page.mouse.move(s.x + 120, s.y + 60, { steps: 10 }); await page.mouse.up(); await settle(page);
  const e = await at(page, id); assert.ok(Math.hypot(e.x - s.x, e.y - s.y) > 40, 'the note ended up somewhere else');
  assert.equal((await messages(page)).filter(m => m.type === 'select').length, 0, 'a drag is not a click'); await page.close();
});

test('filters hide categories and orphans; hidden notes cannot be clicked; shown filters can be undone', { skip }, async () => {
  const { page } = await loaded(); const id = 'Documents/Taxes.md'; const s0 = await at(page, id); assert.ok(s0);
  const shown0 = await page.evaluate(() => GraphApp.debug().shown);
  const shown1 = await page.evaluate(() => GraphApp.setFilter({ hiddenCategories: ['Documents'] })); assert.ok(shown1 < shown0); await settle(page);
  const s1 = await at(page, id); await page.mouse.click(s1.x, s1.y); await new Promise(r => setTimeout(r, 100));
  assert.notEqual((await dbg(page)).selected, id, 'a hidden note cannot be selected');
  await page.evaluate(() => GraphApp.setFilter({})); await settle(page); assert.equal(await page.evaluate(() => GraphApp.debug().shown), shown0); await page.close();
});

test('search highlighting dims everything else and draws the matching labels', { skip }, async () => {
  const { page, errors } = await loaded(); await page.evaluate(() => GraphApp.setHighlight(['People/Alex Rivera.md', 'Groups/Book club.md'])); await settle(page);
  assert.ok((await dbg(page)).labels >= 2); const lit = (await pixels(page)).lit;
  await page.evaluate(() => GraphApp.setHighlight(null)); await settle(page); assert.ok((await pixels(page)).lit > lit, 'clearing the search brings the rest back'); assert.deepEqual(errors, []); await page.close();
});

test('selection from the app (a link in the reader) selects and flies to the note without echoing a message', { skip }, async () => {
  const { page } = await loaded(); const n0 = (await messages(page)).filter(m => m.type === 'select').length;
  await page.evaluate(() => GraphApp.select('Timeline/2026-03.md', { fly: true })); await settle(page);
  const s = await at(page, 'Timeline/2026-03.md'); assert.ok(Math.abs(s.x - 550) < 40 && Math.abs(s.y - 360) < 40); assert.equal((await dbg(page)).selected, 'Timeline/2026-03.md');
  assert.equal((await messages(page)).filter(m => m.type === 'select').length, n0); await page.close();
});

test('a side panel shifts the centre of the view so the map stays visible', { skip }, async () => {
  const { page } = await loaded(); await page.evaluate(() => GraphApp.select('Timeline/2026-03.md', { fly: true })); await settle(page);
  const a = await at(page, 'Timeline/2026-03.md'); await page.evaluate(() => GraphApp.setInsets({ r: 400 })); await settle(page); const b = await at(page, 'Timeline/2026-03.md');
  assert.ok(Math.abs(a.x - b.x - 200) < 20, `centre moved by ${a.x - b.x}`); await page.close();
});

test('a map that is updated keeps its layout, lets new notes grow in beside their neighbours, and goes idle again', { skip }, async () => {
  const { page } = await loaded(); const ids = DATA.nodes.map(n => n.id), before = {}; for (const id of ids.slice(0, 30)) before[id] = await at(page, id);
  const d2 = JSON.parse(JSON.stringify(DATA)); d2.version = 'v2'; d2.nodes.push({ id: 'People/Zed New.md', title: 'Zed New', category: 'People', folder: 'People', tags: [], size: 10, mtime: 1, degree: 1, origin: 'arjunos', role: 'note' });
  const ai = d2.nodes.findIndex(n => n.id === 'Timeline/2026-03.md'); d2.edges.push([d2.nodes.length - 1, ai, 0]);
  const r = await page.evaluate((d) => GraphApp.load(d, null), d2); assert.deepEqual([r.added, r.removed], [1, 0]); await settle(page);
  let moved = 0; for (const id of ids.slice(0, 30)) { const a = await at(page, id); moved += Math.hypot(a.x - before[id].x, a.y - before[id].y); } moved /= 30;
  assert.ok(moved < 60, `existing notes moved ${moved.toFixed(0)}px on average`); assert.ok(await at(page, 'People/Zed New.md')); assert.equal((await dbg(page)).nodes, 103); await page.close();
});

test('pausing from the app stops all drawing even while an animation is under way; resuming continues', { skip }, async () => {
  const { page } = await open(); await page.evaluate((d) => { GraphApp.load(d, null); GraphApp.setActive(false); }, DATA);
  const f0 = (await dbg(page)).frames; await new Promise(r => setTimeout(r, 500)); assert.equal((await dbg(page)).frames, f0, 'no frames while paused');
  await page.evaluate(() => GraphApp.setActive(true)); await settle(page); assert.ok((await dbg(page)).frames > f0); await page.close();
});

test('reduce motion: no fades or gliding, the map is complete on the first frame', { skip }, async () => {
  const { page } = await open(); await page.evaluate((d) => { GraphApp.setOptions({ reduceMotion: true }); GraphApp.load(d, null); }, DATA); await settle(page);
  const p = await pixels(page); assert.ok(p.lit / p.total > 0.01); await page.close();
});

test('hostile note titles are only ever drawn, never run; the page cannot reach the network', { skip }, async () => {
  const d = JSON.parse(JSON.stringify(DATA)); d.nodes[1].title = '<img src=x onerror="window.__pwned=1"><script>window.__pwned=2</script>'; d.nodes[2].title = '\u202Eevil\u0000'.repeat(40);
  const { page, errors } = await loaded({}, d); await page.evaluate((id) => GraphApp.select(id, { fly: false }), d.nodes[1].id); await settle(page);
  assert.equal(await page.evaluate(() => window.__pwned), undefined); assert.equal(await page.evaluate(() => document.querySelectorAll('img,script:not([src])').length), 0);
  const net = await page.evaluate(async () => { try { await fetch('https://example.com/x'); return 'reached'; } catch (e) { return 'blocked'; } }); assert.equal(net, 'blocked');
  assert.equal(errors.filter(e => /PAGEERROR/.test(e)).length, 0); await page.close();
});

test('bad data does not crash the page: empty map, dangling edges, missing fields', { skip }, async () => {
  const { page, errors } = await open();
  await page.evaluate(() => GraphApp.load({ version: 'e', nodes: [], edges: [], categories: [] }, null)); await settle(page); assert.equal((await dbg(page)).nodes, 0);
  await page.evaluate(() => GraphApp.load({ version: 'x', nodes: [{ id: 'a' }, { id: 'b', category: 'zzz', tags: null }], edges: [[0, 5, 0], [0, 0, 0], [0, 1, 0]], categories: [] }, null)); await settle(page);
  assert.equal((await dbg(page)).nodes, 2); assert.equal((await page.evaluate(() => GraphApp.select('nope', {}))), undefined); assert.equal(errors.filter(e => /PAGEERROR/.test(e)).length, 0); await page.close();
});

test('a large map (3,000 notes, 6,000 links) loads, settles and stays responsive', { skip }, async () => {
  const big = JSON.parse(fs.readFileSync('/tmp/big.json', 'utf8').length ? fs.readFileSync('/tmp/big.json', 'utf8') : '{}');
  const { page, errors } = await open(); const t0 = Date.now(); const r = await page.evaluate((d) => { const t = performance.now(); const x = GraphApp.load(d, null); x.ms = performance.now() - t; return x; }, big);
  assert.equal(r.nodes, 3000); assert.ok(r.ms < 2500, `first layout took ${r.ms | 0} ms`); await settle(page, 90000);
  const s = await at(page, big.nodes[5].id); assert.ok(s); await page.mouse.click(s.x, s.y); assert.deepEqual(errors, []); await page.close();
});

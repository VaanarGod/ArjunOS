// SPDX-License-Identifier: MIT
// Copied/adapted from Hermes Agent scripts/whatsapp-bridge/bridge.js, allowlist.js and bridge_auth.js
// (Baileys socket setup, QR pairing via connection.update, reconnect on close except logged-out, self-chat mode that only
// accepts the account's own "message yourself" chat, allow-list with empty = nobody, echo suppression of our own sends,
// bearer-token HTTP API polled by the Python side). Copyright (c) 2025 Nous Research.
// Changes for ArjunOS: node:http instead of express, loopback only, the QR is kept for the app to draw, voice notes are saved
// owner-only for the LOCAL speech engine, logs never contain message text or full ids.
//
// WhatsApp-Web bridges like this one are unofficial: they act as a linked device of YOUR account. Usage: node bridge.mjs
//   env ARJUN_WA_PORT, ARJUN_WA_TOKEN, ARJUN_WA_SESSION (folder), ARJUN_WA_MEDIA (folder), ARJUN_WA_ALLOWED (comma list of numbers)
import { makeWASocket, useMultiFileAuthState, DisconnectReason, downloadMediaMessage, fetchLatestBaileysVersion } from '@whiskeysockets/baileys';
import pino from 'pino';
import http from 'node:http';
import { mkdirSync, writeFileSync, chmodSync, rmSync } from 'node:fs';
import path from 'node:path';
import { randomBytes, timingSafeEqual } from 'node:crypto';

const PORT = parseInt(process.env.ARJUN_WA_PORT || '0', 10);
const TOKEN = process.env.ARJUN_WA_TOKEN || '';
const SESSION_DIR = process.env.ARJUN_WA_SESSION;
const MEDIA_DIR = process.env.ARJUN_WA_MEDIA;
const REPLY_PREFIX = '🤖 ';
if (!TOKEN || !SESSION_DIR || !MEDIA_DIR) { console.error('missing configuration'); process.exit(2); }
mkdirSync(SESSION_DIR, { recursive: true, mode: 0o700 });
mkdirSync(MEDIA_DIR, { recursive: true, mode: 0o700 });

export function normalizeId(value) {
  return String(value || '').trim().replace(/:.*@/, '@').replace(/@.*/, '').replace(/^\+/, '').replace(/[^0-9a-zA-Z]/g, '');
}
export function parseAllowed(raw) {
  return new Set(String(raw || '').split(',').map(normalizeId).filter(Boolean));
}
let ALLOWED = parseAllowed(process.env.ARJUN_WA_ALLOWED);

const logger = pino({ level: 'silent' });
let sock = null;
let state = 'starting';        // starting | qr | connected | disconnected | logged_out
let lastQr = null;
let me = null;
let lastClose = null;          // { code, reason, at }: why the last connection closed, for the app's status line (no message content)
let cachedVersion = null;

// Adapted from Hermes bridge_helpers.js createVersionResolver: WhatsApp rejects clients that announce an outdated web version
// (the connection closes with 405 before a QR code is ever sent), so ask Baileys for the current one, with a timeout and a cache.
async function waVersion() {
  let timer = null;
  try {
    const { version } = await Promise.race([fetchLatestBaileysVersion(), new Promise((_, rej) => { timer = setTimeout(() => rej(new Error('timeout')), 15000); })]);
    if (Array.isArray(version)) cachedVersion = version;
  } catch (e) { console.error('version fetch failed:', String(e?.message || e).slice(0, 120)); }
  finally { if (timer) clearTimeout(timer); }
  return cachedVersion;
}
const inbox = [];
const recentlySent = new Set();

function remember(id) { if (!id) return; recentlySent.add(id); if (recentlySent.size > 500) recentlySent.delete(recentlySent.values().next().value); }

function textOf(m) {
  const c = m || {};
  const inner = c.ephemeralMessage?.message || c.viewOnceMessage?.message || c.viewOnceMessageV2?.message || c;
  return inner.conversation || inner.extendedTextMessage?.text || inner.imageMessage?.caption || inner.videoMessage?.caption || '';
}
function audioOf(m) {
  const c = m || {};
  const inner = c.ephemeralMessage?.message || c;
  return inner.audioMessage || null;
}

async function start() {
  const { state: auth, saveCreds } = await useMultiFileAuthState(SESSION_DIR);
  const version = await waVersion();
  sock = makeWASocket({ ...(version ? { version } : {}), auth, logger, printQRInTerminal: false, browser: ['ArjunOS', 'Chrome', '120.0'], syncFullHistory: false,
                        markOnlineOnConnect: false, getMessage: async () => ({ conversation: '' }) });
  sock.ev.on('creds.update', saveCreds);
  sock.ev.on('connection.update', (u) => {
    const { connection, lastDisconnect, qr } = u;
    if (qr) { lastQr = qr; state = 'qr'; }
    if (connection === 'open') {
      state = 'connected'; lastQr = null; start.failures = 0; lastClose = null;
      me = { id: normalizeId(sock.user?.id), lid: normalizeId(sock.user?.lid), name: sock.user?.name || null };
    } else if (connection === 'close') {
      const code = lastDisconnect?.error?.output?.statusCode;
      lastClose = { code: code ?? null, reason: String(lastDisconnect?.error?.message || '').slice(0, 160), at: Date.now() };
      console.error(`connection closed: ${code} ${lastClose.reason}`);
      if (code === DisconnectReason.loggedOut) { state = 'logged_out'; return; }
      state = 'disconnected';
      const wait = code === 515 ? 1000 : Math.min(60000, 3000 * Math.max(1, (start.failures = (start.failures || 0) + 1)));   // back off on repeated failures
      setTimeout(() => start().catch(() => {}), wait);
    }
  });
  sock.ev.on('messages.upsert', async ({ messages, type }) => {
    if (type !== 'notify' && type !== 'append') return;
    for (const msg of messages) {
      if (!msg.message) continue;
      const chatId = msg.key.remoteJid || '';
      if (chatId.endsWith('@g.us') || chatId.includes('status')) continue;          // groups and status updates never reach ArjunOS
      if (msg.key.fromMe && recentlySent.has(msg.key.id)) continue;               // our own reply coming back
      const chatNumber = normalizeId(chatId);
      const altNumber = normalizeId(msg.key.remoteJidAlt || '');
      const selfChat = !!me && msg.key.fromMe && (chatNumber === me.id || chatNumber === me.lid);
      const allowed = !msg.key.fromMe && ALLOWED.size > 0 && (ALLOWED.has(chatNumber) || (altNumber && ALLOWED.has(altNumber)));
      if (!selfChat && !allowed) continue;                                         // empty allow-list = only your own self-chat
      let text = textOf(msg.message);
      if (msg.key.fromMe && text.startsWith(REPLY_PREFIX)) continue;
      const ev = { id: msg.key.id, chatId, sender: selfChat ? 'self' : (altNumber || chatNumber), selfChat, text, at: Number(msg.messageTimestamp || 0) };
      const audio = audioOf(msg.message);
      if (audio) {
        try {
          const buf = await downloadMediaMessage(msg, 'buffer', {}, { logger, reuploadRequest: sock.updateMediaMessage });
          if (buf.length <= 16 * 1024 * 1024) {
            const file = path.join(MEDIA_DIR, `${randomBytes(8).toString('hex')}.ogg`);
            writeFileSync(file, buf, { mode: 0o600 }); chmodSync(file, 0o600);
            ev.audio = file; ev.voiceNote = !!audio.ptt; ev.seconds = audio.seconds || 0;
          }
        } catch { ev.audioError = true; }
      }
      if (!ev.text && !ev.audio) continue;
      inbox.push(ev);
      if (inbox.length > 200) inbox.shift();
    }
  });
}

function authorized(req) {
  const a = Buffer.from(String(req.headers.authorization || '')); const b = Buffer.from(`Bearer ${TOKEN}`);
  return a.length === b.length && timingSafeEqual(a, b);
}
function body(req) {
  return new Promise((resolve) => {
    let d = ''; req.on('data', (c) => { d += c; if (d.length > 1e6) req.destroy(); });
    req.on('end', () => { try { resolve(JSON.parse(d || '{}')); } catch { resolve({}); } });
  });
}
function send(res, code, obj) { res.writeHead(code, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(obj)); }

const server = http.createServer(async (req, res) => {
  if (!authorized(req)) return send(res, 401, { error: 'unauthorized' });
  const url = new URL(req.url, 'http://127.0.0.1');
  if (req.method === 'GET' && url.pathname === '/health') return send(res, 200, { state, me, qr: state === 'qr' ? lastQr : null, queued: inbox.length, lastClose });
  if (req.method === 'GET' && url.pathname === '/messages') return send(res, 200, inbox.splice(0, inbox.length));
  if (req.method === 'POST' && url.pathname === '/allowed') { const b = await body(req); ALLOWED = parseAllowed(b.allowed); return send(res, 200, { allowed: [...ALLOWED] }); }
  if (req.method === 'POST' && url.pathname === '/send') {
    if (!sock || state !== 'connected') return send(res, 503, { error: 'not connected' });
    const b = await body(req);
    const target = String(b.chatId || '');
    const n = normalizeId(target);
    if (!target || !b.message || !(n === me?.id || n === me?.lid || ALLOWED.has(n))) return send(res, 403, { error: 'only your own chat or allowed numbers' });
    try {
      const chunks = String(b.message).match(/[\s\S]{1,3500}/g) || [];
      const ids = [];
      for (const c of chunks) { const s = await sock.sendMessage(target, { text: REPLY_PREFIX + c }); remember(s?.key?.id); ids.push(s?.key?.id); }
      return send(res, 200, { ok: true, ids });
    } catch (e) { return send(res, 500, { error: String(e?.message || e).slice(0, 200) }); }
  }
  if (req.method === 'POST' && url.pathname === '/logout') {
    try { await sock?.logout(); } catch {}
    rmSync(SESSION_DIR, { recursive: true, force: true }); state = 'logged_out';
    send(res, 200, { ok: true }); setTimeout(() => process.exit(0), 200); return;
  }
  send(res, 404, { error: 'not found' });
});
server.listen(PORT, '127.0.0.1', () => { process.stdout.write(JSON.stringify({ event: 'listening', port: server.address().port }) + '\n'); });
start().catch((e) => { state = 'disconnected'; console.error('start failed:', String(e?.message || e).slice(0, 200)); });

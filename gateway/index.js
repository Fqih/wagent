// WhatsApp <-> agent bridge. Owns the Baileys socket; everything else lives in the agent.
// Unpaired = idle: pairing codes are only requested on POST /pair, never in a loop.
import { createServer } from 'node:http'
import { mkdir, rm, writeFile } from 'node:fs/promises'
import path from 'node:path'
import makeWASocket, { useMultiFileAuthState, Browsers, downloadMediaMessage } from 'baileys'
import pino from 'pino'
import { Whitelist, Dedup, closeAction, nextDelay, handleUpsert, normalizeNumber, MAX_MEDIA_BYTES } from './lib.js'

const PORT = Number(process.env.PORT || 3000)
const AGENT_URL = process.env.AGENT_URL || 'http://agent:8000'
const TOKEN = process.env.GATEWAY_TOKEN
const AUTH_DIR = process.env.AUTH_DIR || '/data/auth/session'
const FILES_DIR = process.env.FILES_DIR || '/data/files'
if (!TOKEN) throw new Error('GATEWAY_TOKEN is required')

const logger = pino({ level: process.env.LOG_LEVEL || 'warn' })
const whitelist = new Whitelist()
const dedup = new Dedup()
const status = { state: 'starting', me: null, pairing_code: null, last_message_at: null, error: null }
let sock = null
let attempt = 0
let retryTimer = null

async function agent(pathname, body) {
  const res = await fetch(AGENT_URL + pathname, {
    method: body ? 'POST' : 'GET',
    headers: { 'content-type': 'application/json', 'x-gateway-token': TOKEN },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(10_000),
  })
  if (!res.ok) throw new Error(`agent ${pathname}: HTTP ${res.status}`)
  return res.json()
}

// The agent stores the allowed numbers; LIDs are looked up once connected.
async function refreshWhitelist() {
  const { numbers } = await agent('/internal/whitelist')
  whitelist.setNumbers(numbers)
  if (status.state === 'open') {
    const lids = await Promise.all(numbers.map((n) =>
      sock.signalRepository.lidMapping.getLIDForPN(`${normalizeNumber(n)}@s.whatsapp.net`).catch(() => null)))
    whitelist.setLids(lids.filter(Boolean))
  }
}

async function forward(body) {
  for (let i = 0; i < 3; i++) {
    try {
      await agent('/internal/webhook', body)
      status.last_message_at = new Date().toISOString()
      return true
    } catch (err) {
      logger.warn({ err: err.message, id: body.wa_msg_id }, 'forward failed')
      await new Promise((r) => setTimeout(r, 1000 * 3 ** i))
    }
  }
  return false
}

const EXT = {
  'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp', 'application/pdf': 'pdf',
  'audio/ogg': 'ogg', 'audio/mpeg': 'mp3', 'audio/mp4': 'm4a', 'audio/aac': 'aac',
}

// Saves an accepted attachment under FILES_DIR/inbox and returns the path relative to FILES_DIR.
async function saveMedia(msg, media) {
  const buffer = await downloadMediaMessage(msg, 'buffer', {}, { logger, reuploadRequest: sock.updateMediaMessage })
  if (buffer.length > MAX_MEDIA_BYTES) throw new Error('too large')
  const fromName = media.filename?.match(/\.([A-Za-z0-9]{1,8})$/)?.[1]
  const ext = (fromName || EXT[media.mime.split(';')[0].trim()] || 'bin').toLowerCase()
  const rel = `inbox/${msg.key.id.replace(/[^A-Za-z0-9_-]/g, '')}.${ext}`
  await mkdir(path.join(FILES_DIR, 'inbox'), { recursive: true })
  await writeFile(path.join(FILES_DIR, rel), buffer)
  return rel
}

async function connect(pairPhone = null) {
  clearTimeout(retryTimer)
  sock?.end(undefined)
  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR)
  const registered = state.creds.registered
  sock = makeWASocket({ auth: state, logger, browser: Browsers.ubuntu('Chrome'), markOnlineOnConnect: false })
  const current = sock
  let codeRequested = false
  status.state = registered ? 'connecting' : 'pairing'

  current.ev.on('creds.update', saveCreds)
  current.ev.on('messages.upsert', (upsert) => handleUpsert(upsert, {
    whitelist, dedup, post: forward, saveMedia,
    resolveLid: (jid) => current.signalRepository.lidMapping.getPNForLID(jid).catch(() => null),
  }).catch((err) => logger.error({ err: err.message }, 'upsert failed')))

  current.ev.on('connection.update', async ({ connection, lastDisconnect, qr }) => {
    if (current !== sock) return
    // The first QR event means the socket finished its handshake; asking earlier fails with "Connection Closed".
    if (pairPhone && !registered && !codeRequested && qr) {
      codeRequested = true
      try {
        status.pairing_code = await current.requestPairingCode(pairPhone)
      } catch (err) {
        status.error = `pairing failed: ${err.message}`
      }
    }
    if (connection === 'open') {
      Object.assign(status, { state: 'open', me: current.user?.id ?? null, pairing_code: null, error: null })
      attempt = 0
      refreshWhitelist().catch((err) => logger.warn({ err: err.message }, 'whitelist refresh failed'))
    }
    if (connection === 'close') {
      const code = lastDisconnect?.error?.output?.statusCode
      const action = closeAction(code)
      if (action === 'restart') return connect()
      if (action === 'stop') {
        Object.assign(status, { state: code === 401 ? 'logged_out' : 'stopped', error: `closed with code ${code}` })
        return
      }
      if (!registered && !current.authState.creds.registered) {
        Object.assign(status, { state: 'unpaired', pairing_code: null }) // code expired; user presses Pair again
        return
      }
      const delay = nextDelay(attempt++)
      Object.assign(status, { state: 'reconnecting', error: `closed with code ${code}, retry in ${Math.round(delay / 1000)}s` })
      retryTimer = setTimeout(() => connect().catch((err) => logger.error({ err: err.message }, 'reconnect failed')), delay)
    }
  })
}

async function send({ jid, text, file_path, mime, filename, quoted_id }) {
  if (status.state !== 'open') throw Object.assign(new Error(`whatsapp is ${status.state}`), { status: 503 })
  let content = { text }
  if (file_path) {
    const resolved = path.resolve(FILES_DIR, file_path)
    if (!resolved.startsWith(path.resolve(FILES_DIR) + path.sep)) throw Object.assign(new Error('file outside store'), { status: 400 })
    content = mime?.startsWith('image/')
      ? { image: { url: resolved }, caption: text }
      : { document: { url: resolved }, mimetype: mime || 'application/octet-stream', fileName: filename, caption: text }
  }
  const quoted = quoted_id ? { key: { remoteJid: jid, id: quoted_id, fromMe: false }, message: { conversation: '' } } : undefined
  const sent = await sock.sendMessage(jid, content, { quoted })
  return { id: sent.key.id }
}

const routes = {
  'GET /status': async () => status,
  'POST /pair': async ({ phone }) => {
    const number = normalizeNumber(phone)
    await rm(AUTH_DIR, { recursive: true, force: true }) // pairing always starts from a clean session
    Object.assign(status, { pairing_code: null, error: null })
    await connect(number)
    for (let i = 0; i < 40 && !status.pairing_code && !status.error; i++) await new Promise((r) => setTimeout(r, 250))
    if (!status.pairing_code) throw new Error(status.error || 'no pairing code received')
    return { code: status.pairing_code }
  },
  'POST /logout': async () => {
    clearTimeout(retryTimer)
    await sock?.logout().catch(() => {})
    sock = null
    await rm(AUTH_DIR, { recursive: true, force: true })
    Object.assign(status, { state: 'unpaired', me: null, pairing_code: null, error: null })
    return status
  },
  'POST /send': send,
  'POST /whitelist/refresh': async () => {
    await refreshWhitelist()
    return { numbers: whitelist.numbers.size, lids: whitelist.lids.size }
  },
}

createServer(async (req, res) => {
  const reply = (code, body) => res.writeHead(code, { 'content-type': 'application/json' }).end(JSON.stringify(body))
  if (req.url === '/health') return reply(200, { state: status.state })
  if (req.headers['x-gateway-token'] !== TOKEN) return reply(401, { error: 'unauthorized' })
  const route = routes[`${req.method} ${req.url}`]
  if (!route) return reply(404, { error: 'not found' })
  try {
    let raw = ''
    for await (const chunk of req) raw += chunk
    reply(200, await route(raw ? JSON.parse(raw) : {}))
  } catch (err) {
    reply(err.status || 500, { error: err.message })
  }
}).listen(PORT, () => logger.warn(`gateway listening on ${PORT}`))

refreshWhitelist().catch((err) => logger.warn({ err: err.message }, 'initial whitelist load failed'))
setInterval(() => refreshWhitelist().catch(() => {}), 60_000)
try {
  const { state } = await useMultiFileAuthState(AUTH_DIR)
  if (state.creds.registered) await connect()
  else status.state = 'unpaired'
} catch (err) { // keep serving /status so the UI can show what is wrong instead of a restart loop
  Object.assign(status, { state: 'error', error: `startup failed: ${err.message}` })
  logger.error({ err: err.message }, 'startup failed')
}

// Pure gateway logic: who may talk to the agent, dedup, reconnect policy, message forwarding.
// index.js wires this to Baileys and HTTP; keeping it here makes it testable without WhatsApp.

const MAX_BACKOFF_MS = 300_000
export const MAX_MEDIA_BYTES = 10 * 1024 * 1024

export function normalizeNumber(input) {
  const digits = String(input).replace(/\D/g, '')
  if (digits.startsWith('0')) throw new Error(`"${input}": use the international format with a country code, e.g. 62812...`)
  if (digits.length < 8 || digits.length > 15) throw new Error(`"${input}": invalid phone number`)
  return digits
}

export function userOf(jid) {
  return String(jid || '').split('@')[0].split(':')[0]
}

const isDirect = (jid) => /@(s\.whatsapp\.net|lid)$/.test(jid || '')

export class Whitelist {
  constructor(numbers = []) {
    this.numbers = new Set(numbers.map(normalizeNumber))
    this.lids = new Set()
  }

  setNumbers(numbers) {
    this.numbers = new Set(numbers.map(normalizeNumber))
    this.lids = new Set()
  }

  setLids(lids) {
    this.lids = new Set(lids.map(userOf))
  }

  allows(jids) {
    return jids.some((jid) => {
      const user = userOf(jid)
      return jid.endsWith('@lid') ? this.lids.has(user) : this.numbers.has(user)
    })
  }
}

export class Dedup {
  constructor(max = 5000) {
    this.max = max
    this.ids = new Set()
  }

  has(id) {
    return this.ids.has(id)
  }

  add(id) {
    this.ids.add(id)
    if (this.ids.size > this.max) this.ids.delete(this.ids.values().next().value)
  }
}

// DisconnectReason codes from Baileys. Stopping on logout/replaced avoids fighting another
// session or burning pairing attempts; only transient failures are retried.
export function closeAction(statusCode) {
  if (statusCode === 515) return 'restart' // restartRequired, normal right after pairing
  if ([401, 403, 440, 500].includes(statusCode)) return 'stop' // loggedOut, forbidden, replaced, badSession
  return 'backoff'
}

export function nextDelay(attempt) {
  const base = Math.min(2000 * 2 ** attempt, MAX_BACKOFF_MS)
  return base + Math.floor(Math.random() * base * 0.2)
}

function textOf(message = {}) {
  return message.conversation
    ?? message.extendedTextMessage?.text
    ?? message.imageMessage?.caption
    ?? message.documentMessage?.caption
    ?? message.documentWithCaptionMessage?.message?.documentMessage?.caption
    ?? ''
}

// The attachment of a message, if any. Videos, voice notes and stickers are reported so the
// agent can say they are not supported instead of silently ignoring them.
export function mediaOf(message = {}) {
  const doc = message.documentMessage ?? message.documentWithCaptionMessage?.message?.documentMessage
  const [kind, part] = message.imageMessage ? ['image', message.imageMessage]
    : doc ? ['document', doc]
      : message.videoMessage ? ['video', message.videoMessage]
        : message.audioMessage ? ['audio', message.audioMessage]
          : message.stickerMessage ? ['sticker', message.stickerMessage]
            : [null, null]
  if (!kind) return null
  return { kind, mime: part.mimetype || 'application/octet-stream', filename: part.fileName || null, size: Number(part.fileLength) || 0 }
}

// Why an attachment is not downloaded, or null when it is accepted.
export function mediaRejection(media) {
  if (!['image', 'document'].includes(media.kind)) return `${media.kind}_not_supported`
  if (media.size > MAX_MEDIA_BYTES) return 'too_large'
  return null
}

function quotedIdOf(message = {}) {
  const inner = Object.values(message).find((part) => part && typeof part === 'object' && part.contextInfo)
  return inner?.contextInfo?.stanzaId ?? null
}

// Every JID that may identify the sender: the chat JID, its alternate (PN for LID chats and back),
// and the phone number behind an LID when the mapping store knows it.
async function senderJids(key, resolveLid) {
  const jids = [key.remoteJid, key.remoteJidAlt].filter(Boolean)
  for (const jid of [...jids]) {
    if (jid.endsWith('@lid')) {
      const pn = await resolveLid(jid)
      if (pn) jids.push(pn)
    }
  }
  return jids
}

export async function handleUpsert({ type, messages }, { whitelist, dedup, post, resolveLid, saveMedia }) {
  if (type !== 'notify') return
  for (const msg of messages) {
    const { key } = msg
    if (!key?.id || key.fromMe || !isDirect(key.remoteJid) || dedup.has(key.id)) continue
    if (!whitelist.allows(await senderJids(key, resolveLid))) continue
    const body = {
      wa_msg_id: key.id,
      jid: key.remoteJid,
      text: textOf(msg.message),
      quoted_id: quotedIdOf(msg.message),
      ts: Number(msg.messageTimestamp) || Math.floor(Date.now() / 1000),
    }
    const media = mediaOf(msg.message)
    if (media) {
      const rejected = mediaRejection(media)
      if (rejected) {
        body.media_error = rejected
      } else {
        try {
          body.media = { ...media, path: await saveMedia(msg, media) }
        } catch {
          body.media_error = 'download_failed'
        }
      }
    }
    if (await post(body)) dedup.add(key.id)
  }
}

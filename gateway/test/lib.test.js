import { test } from 'node:test'
import assert from 'node:assert/strict'
import { normalizeNumber, userOf, Whitelist, Dedup, closeAction, nextDelay, handleUpsert, mediaOf, MAX_MEDIA_BYTES } from '../lib.js'

const OWNER = '6281200000001'
const dm = (id, from, extra = {}, message = { conversation: 'hai' }) =>
  ({ key: { id, remoteJid: from, fromMe: false, ...extra }, message, messageTimestamp: 1_700_000_000 })

test('normalizeNumber keeps digits and requires a country code', () => {
  assert.equal(normalizeNumber('+62 812-0000-0001'), OWNER)
  assert.throws(() => normalizeNumber('0812 0000 0001'), /country code/)
  assert.throws(() => normalizeNumber('12'), /invalid/)
})

test('userOf strips device suffix and domain', () => {
  assert.equal(userOf(`${OWNER}:12@s.whatsapp.net`), OWNER)
  assert.equal(userOf('987654321@lid'), '987654321')
})

test('whitelist accepts the number, its alt JID or a mapped LID, nothing else', async () => {
  const wl = new Whitelist([OWNER])
  wl.setLids(['555@lid'])
  assert.ok(wl.allows([`${OWNER}@s.whatsapp.net`]))
  assert.ok(wl.allows(['555@lid']))
  assert.ok(wl.allows(['999@lid', `${OWNER}@s.whatsapp.net`]))
  assert.ok(!wl.allows(['6281299999999@s.whatsapp.net']))
  assert.ok(!wl.allows([]))
})

test('dedup remembers ids up to a limit', () => {
  const d = new Dedup(2)
  d.add('a'); d.add('b'); d.add('c')
  assert.ok(!d.has('a'))
  assert.ok(d.has('b') && d.has('c'))
})

test('close codes: logout and replaced stop, restartRequired restarts, others back off', () => {
  assert.equal(closeAction(401), 'stop')
  assert.equal(closeAction(440), 'stop')
  assert.equal(closeAction(515), 'restart')
  assert.equal(closeAction(408), 'backoff')
  assert.equal(closeAction(undefined), 'backoff')
})

test('backoff grows and is capped at 5 minutes', () => {
  assert.ok(nextDelay(0) >= 2000 && nextDelay(0) < 3000)
  assert.ok(nextDelay(20) <= 300_000 * 1.2)
})

function deps(extra = {}) {
  const posted = []
  return {
    posted,
    whitelist: new Whitelist([OWNER]),
    dedup: new Dedup(100),
    resolveLid: async () => null,
    post: async (body) => { posted.push(body); return true },
    ...extra,
  }
}

test('non-whitelisted, own, group and status messages never reach the agent', async () => {
  const d = deps()
  await handleUpsert({ type: 'notify', messages: [
    dm('1', '6281299999999@s.whatsapp.net'),
    dm('2', `${OWNER}@s.whatsapp.net`, { fromMe: true }),
    dm('3', '120363000000@g.us', { participant: `${OWNER}@s.whatsapp.net` }),
    dm('4', 'status@broadcast'),
  ] }, d)
  assert.deepEqual(d.posted, [])
})

test('whitelisted DM is forwarded once with text and quoted id', async () => {
  const d = deps()
  const msg = dm('ABC', '555@lid', { remoteJidAlt: `${OWNER}@s.whatsapp.net` },
    { extendedTextMessage: { text: 'ya', contextInfo: { stanzaId: 'BOT1' } } })
  await handleUpsert({ type: 'notify', messages: [msg] }, d)
  await handleUpsert({ type: 'notify', messages: [msg] }, d)
  assert.equal(d.posted.length, 1)
  assert.deepEqual(d.posted[0], { wa_msg_id: 'ABC', jid: '555@lid', text: 'ya', quoted_id: 'BOT1', ts: 1_700_000_000 })
})

test('LID without alt is resolved through the mapping store', async () => {
  const d = deps({ resolveLid: async (jid) => (jid === '777@lid' ? `${OWNER}@s.whatsapp.net` : null) })
  await handleUpsert({ type: 'notify', messages: [dm('L1', '777@lid'), dm('L2', '778@lid')] }, d)
  assert.deepEqual(d.posted.map((p) => p.wa_msg_id), ['L1'])
})

test('failed forward is not marked as seen, so a redelivery is retried', async () => {
  let ok = false
  const d = deps({ post: async (body) => { d.posted.push(body); return ok } })
  const msg = dm('R1', `${OWNER}@s.whatsapp.net`)
  await handleUpsert({ type: 'notify', messages: [msg] }, d)
  ok = true
  await handleUpsert({ type: 'notify', messages: [msg] }, d)
  await handleUpsert({ type: 'notify', messages: [msg] }, d)
  assert.equal(d.posted.length, 2)
})

test('history sync (type append) is ignored', async () => {
  const d = deps()
  await handleUpsert({ type: 'append', messages: [dm('H1', `${OWNER}@s.whatsapp.net`)] }, d)
  assert.deepEqual(d.posted, [])
})

test('media: accepted files are saved and forwarded, others are reported', async () => {
  const posted = []
  const saved = []
  const deps = {
    whitelist: new Whitelist([OWNER]), dedup: new Dedup(), resolveLid: async () => null,
    post: async (body) => { posted.push(body); return true },
    saveMedia: async (msg) => { saved.push(msg.key.id); if (msg.key.id === 'BROKEN') throw new Error('net'); return `inbox/${msg.key.id}.pdf` },
  }
  const from = `${OWNER}@s.whatsapp.net`
  const pdf = { documentWithCaptionMessage: { message: { documentMessage: { mimetype: 'application/pdf', fileName: 'slip.pdf', fileLength: 2048, caption: '/convert docx' } } } }
  const big = { imageMessage: { mimetype: 'image/jpeg', fileLength: MAX_MEDIA_BYTES + 1 } }
  const video = { videoMessage: { mimetype: 'video/mp4', fileLength: 10 } }
  const voice = { audioMessage: { mimetype: 'audio/ogg; codecs=opus', fileLength: 9000, ptt: true } }
  await handleUpsert({ type: 'notify', messages: [dm('DOC', from, {}, pdf), dm('BIG', from, {}, big), dm('VID', from, {}, video), dm('BROKEN', from, {}, pdf), dm('VN', from, {}, voice)] }, deps)
  assert.deepEqual(saved, ['DOC', 'BROKEN', 'VN'])
  assert.equal(posted[4].media.kind, 'audio')
  assert.deepEqual(posted[0].media, { kind: 'document', mime: 'application/pdf', filename: 'slip.pdf', size: 2048, path: 'inbox/DOC.pdf' })
  assert.equal(posted[0].text, '/convert docx')
  assert.equal(posted[1].media_error, 'too_large')
  assert.equal(posted[2].media_error, 'video_not_supported')
  assert.equal(posted[3].media_error, 'download_failed')
  assert.equal(mediaOf({ conversation: 'hi' }), null)
})

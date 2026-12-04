import { $, api, busy, el, phone, when, WA_STATE } from '../core.js'

let timer = null
let last = null

const secs = (ms) => (ms == null ? '–' : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`)

function tile(cls, label, ...body) {
  return el('section', { class: `tile ${cls}` }, el('h2', { class: 'tile-label' }, label), ...body)
}

function metric(value, unit, state) {
  return el('p', { class: 'metric', 'data-state': state }, value, unit ? el('span', { class: 'unit' }, unit) : null)
}

function whatsappTile(o) {
  const state = o.whatsapp.state
  return tile('span-2', 'WhatsApp',
    el('p', { class: 'status-line' }, el('span', { class: 'dot', 'data-state': state }), WA_STATE[state] || state),
    el('p', { class: 'muted' }, o.whatsapp.me ? `Bot number ${phone(o.whatsapp.me)}` : 'No bot linked yet'),
    el('a', { class: 'tile-link', href: '#/whatsapp' }, 'Manage →'))
}

function assistantTile(o) {
  const out = el('p', { class: 'muted small', role: 'status' })
  const ping = el('button', { type: 'button', disabled: !o.assistant.configured }, 'Ping LLM')
  ping.addEventListener('click', () => busy(ping, out, async () => {
    const llm = (await api('/api/assistant')).llm
    const { ms, reply } = await api('/api/assistant/test', { method: 'POST', body: { base_url: llm.base_url, model: llm.model } })
    return `Answered "${reply}" in ${secs(ms)}`
  }))
  const state = o.assistant.configured ? 'open' : 'unpaired'
  return tile('span-2', 'Assistant',
    el('p', { class: 'status-line' }, el('span', { class: 'dot', 'data-state': state }),
      o.assistant.configured ? o.assistant.name : 'LLM not connected'),
    el('p', { class: 'muted ellipsis' }, o.assistant.model || 'Pick a model under Assistant'),
    el('div', { class: 'row' }, ping, el('a', { class: 'tile-link', href: '#/assistant' }, 'Settings →')),
    out)
}

function latencyTile(r) {
  return tile('', 'Reply time · 24h',
    metric(secs(r.avg_ms), 'avg'),
    el('p', { class: 'muted small' }, `p95 ${secs(r.p95_ms)}`))
}

function repliesTile(r) {
  return tile('', 'Replies · 24h',
    metric(String(r.replies), ''),
    el('p', { class: r.errors ? 'error small' : 'muted small' }, r.errors ? `${r.errors} failed` : 'no failures'))
}

function todayTile(o) {
  return tile('', 'Today',
    metric(String(o.stats.received_today), 'in'),
    el('p', { class: 'muted small' }, `${o.stats.sent_today} replies · ${o.timezone}`))
}

function accessTile(o) {
  return tile('', 'Allowed numbers',
    metric(String(o.allowed_numbers), ''),
    el('a', { class: 'tile-link small', href: '#/access' }, 'Edit →'))
}

function activityTile(hours) {
  const max = Math.max(1, ...hours.map((h) => h.received + h.sent))
  const bars = hours.map((h) => {
    const hour = new Date(h.hour).getHours()
    const bar = el('div', { class: 'bar', title: `${hour}:00  ${h.received} in · ${h.sent} out` },
      el('span', { class: 'bar-in' }), el('span', { class: 'bar-out' }))
    bar.children[0].style.height = `${(h.received / max) * 100}%`
    bar.children[1].style.height = `${(h.sent / max) * 100}%`
    return bar
  })
  return tile('span-4', 'Activity · last 24 hours',
    el('div', { class: 'chart' }, ...bars),
    el('p', { class: 'legend muted small' },
      el('span', { class: 'key key-in' }), 'received ', el('span', { class: 'key key-out' }), 'replies'))
}

function backupTile(o) {
  const b = o.last_backup
  return tile('', 'Last backup',
    metric(b ? when(b.created) : 'none', ''),
    el('a', { class: 'tile-link small', href: '#/system' }, b ? 'Backups →' : 'Set up →'))
}

function setupTile(o) {
  const steps = [
    [o.whatsapp.state === 'open', 'Link the bot WhatsApp number', '#/whatsapp'],
    [o.allowed_numbers > 0, 'Allow your own number', '#/access'],
    [o.assistant.configured, 'Connect an LLM', '#/assistant'],
    [o.stats.total > 0, 'Send the bot a message', null],
  ]
  if (steps.every(([done]) => done)) return null
  return tile('span-2', 'Finish setting up',
    el('ul', { class: 'checks' }, ...steps.map(([done, text, href]) => el('li', {},
      el('input', { type: 'checkbox', checked: done, disabled: true, 'aria-label': text }),
      href && !done ? el('a', { href }, text) : el('span', { class: done ? 'muted' : '' }, text)))))
}

function errorTile(r) {
  if (!r.last_error) return null
  return tile('span-2', 'Last error', el('p', { class: 'error small mono' }, r.last_error))
}

function recentTile(o) {
  return tile('span-2 tall', 'Recent messages',
    el('ul', { class: 'feed' }, ...(o.recent.length
      ? o.recent.map((m) => el('li', { class: m.role },
        el('span', { class: 'muted small' }, `${m.role === 'user' ? phone(m.jid) : 'assistant'} · ${when(m.created_at)}`),
        el('span', { class: 'msg-text' }, m.content)))
      : [el('li', { class: 'muted' }, 'Nothing yet. Send the bot a message on WhatsApp.')])),
    el('a', { class: 'tile-link', href: '#/chats' }, 'All chats →'))
}

async function refresh() {
  try {
    const o = await api('/api/overview')
    last = o
    $('overview-error').textContent = ''
    const r = o.replies_24h
    $('overview-grid').replaceChildren(...[
      whatsappTile(o), assistantTile(o),
      latencyTile(r), repliesTile(r), todayTile(o), backupTile(o),
      activityTile(o.hourly),
      setupTile(o), errorTile(r), recentTile(o),
    ].filter(Boolean))
  } catch (err) {
    $('overview-error').textContent = err.message
  }
}

export default {
  enter() {
    if (!last) $('overview-grid').replaceChildren(el('p', { class: 'muted' }, 'Loading…'))
    refresh()
    timer = setInterval(() => { if (!document.hidden) refresh() }, 15000)
  },
  leave() {
    clearInterval(timer)
  },
}

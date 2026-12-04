import { $, api, el, phone, when, WA_STATE } from '../core.js'

let timer = null

function card(label, value, detail, state) {
  return el('div', { class: 'stat' },
    el('span', { class: 'stat-label' }, label),
    el('strong', { class: 'stat-value', 'data-state': state }, value),
    el('span', { class: 'muted small' }, detail || ''))
}

function setupSteps(o) {
  const steps = [
    [o.whatsapp.state === 'open', 'Link the bot WhatsApp number', '#/whatsapp'],
    [o.allowed_numbers > 0, 'Allow your own number', '#/access'],
    [o.assistant.configured, 'Connect an LLM', '#/assistant'],
  ]
  if (steps.every(([done]) => done)) return null
  return el('section', { class: 'card' },
    el('h2', {}, 'Finish setting up'),
    el('ol', { class: 'checklist' }, ...steps.map(([done, text, href]) =>
      el('li', { class: done ? 'done' : '' }, done ? text : el('a', { href }, text)))))
}

async function refresh() {
  try {
    const o = await api('/api/overview')
    $('overview-error').textContent = ''
    const s = o.stats
    $('overview-cards').replaceChildren(
      card('WhatsApp', WA_STATE[o.whatsapp.state] || o.whatsapp.state, phone(o.whatsapp.me), o.whatsapp.state),
      card('Assistant', o.assistant.configured ? o.assistant.name : 'not set up',
        o.assistant.model, o.assistant.configured ? 'open' : 'unpaired'),
      card('Today', `${s.received_today} in · ${s.sent_today} out`, `${o.timezone}`),
      card('Allowed numbers', String(o.allowed_numbers), s.last_received ? `last message ${when(s.last_received)}` : 'no messages yet'),
    )
    const steps = setupSteps(o)
    $('overview-setup').replaceChildren(...(steps ? [steps] : []))
    $('overview-recent').replaceChildren(...(o.recent.length
      ? o.recent.map((m) => el('li', { class: `msg ${m.role}` },
        el('span', { class: 'muted small' }, `${m.role === 'user' ? phone(m.jid) : 'assistant'} · ${when(m.created_at)}`),
        el('span', { class: 'msg-text' }, m.content)))
      : [el('li', { class: 'muted' }, 'Nothing yet. Send the bot a message on WhatsApp.')]))
  } catch (err) {
    $('overview-error').textContent = err.message
  }
}

export default {
  enter() {
    refresh()
    timer = setInterval(refresh, 10000)
  },
  leave() {
    clearInterval(timer)
  },
}

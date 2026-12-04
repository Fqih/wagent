import { $, api, busy, confirmInline, el } from '../core.js'

let tz = 'UTC'

// Times shown in the assistant's time zone, the same one the bot and the forms use.
const at = (iso) => new Date(iso).toLocaleString([], {
  timeZone: tz, weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
})

const STATUS = {
  pending: ['open', 'waiting'], sending: ['pairing', 'sending'], sent: ['', 'sent'], cancelled: ['', 'cancelled'],
  failed: ['error', 'failed'], ambiguous: ['pairing', 'maybe sent'],
}

function fail(err) { $('schedule-msg').textContent = err.message }

function remove(box, question, path) {
  confirmInline(box, question, 'Yes', async () => {
    try { await api(path, { method: 'DELETE' }); load() } catch (err) { fail(err) }
  })
}

function eventRow(e) {
  const actions = el('div', { class: 'file-actions' })
  const del = el('button', { type: 'button', class: 'danger' }, 'Delete')
  del.addEventListener('click', () => remove(actions, 'Delete event?', `/api/schedule/events/${e.id}`))
  actions.append(del)
  return el('li', { class: 'file' },
    el('div', { class: 'file-main' },
      el('strong', { class: 'ellipsis' }, e.title),
      el('span', { class: 'muted small' }, at(e.start_at)),
      e.notes ? el('span', { class: 'small ellipsis' }, e.notes) : null),
    actions)
}

function reminderRow(r) {
  const [state, label] = STATUS[r.status] || ['', r.status]
  const actions = el('div', { class: 'file-actions' })
  if (r.status === 'pending') {
    const del = el('button', { type: 'button', class: 'danger' }, 'Cancel')
    del.addEventListener('click', () => remove(actions, 'Cancel reminder?', `/api/schedule/reminders/${r.id}`))
    actions.append(del)
  }
  if (r.status === 'ambiguous' || r.status === 'failed') {
    const again = el('button', { type: 'button' }, 'Send now')
    again.addEventListener('click', () => busy(again, $('schedule-msg'), async () => {
      await api(`/api/schedule/reminders/${r.id}/resend`, { method: 'POST' })
      load()
    }))
    actions.append(again)
  }
  const detail = [at(r.due_at), r.repeat && `repeats ${r.repeat}`].filter(Boolean).join(' · ')
  return el('li', { class: 'file' },
    el('div', { class: 'file-main' },
      el('strong', { class: 'ellipsis' }, r.text),
      el('span', { class: 'muted small' }, detail),
      r.last_error && r.status !== 'sent' ? el('span', { class: 'error small ellipsis', title: r.last_error }, r.last_error) : null),
    el('span', { class: 'badge status-pill', 'data-state': state }, label),
    actions)
}

const empty = (text) => el('li', { class: 'muted' }, text)

async function load() {
  $('schedule-msg').textContent = ''
  try {
    const data = await api('/api/schedule')
    tz = data.timezone
    for (const node of document.querySelectorAll('.tz-label')) node.textContent = tz
    $('event-list').replaceChildren(...(data.events.length ? data.events.map(eventRow)
      : [empty('No upcoming events. Tell the bot "besok jam 10 rapat sama Budi".')]))
    $('reminder-list').replaceChildren(...(data.reminders.length ? data.reminders.map(reminderRow)
      : [empty('No reminders yet.')]))
  } catch (err) {
    fail(err)
  }
}

export default {
  init() {
    $('event-form').addEventListener('submit', (e) => {
      e.preventDefault()
      busy(e.submitter, $('ev-out'), async () => {
        const remind = $('ev-remind').value
        await api('/api/schedule/events', { method: 'POST', body: {
          title: $('ev-title').value, start_at: $('ev-start').value, notes: $('ev-notes').value,
          remind_minutes_before: remind === '' ? null : Number(remind),
        } })
        e.target.reset()
        load()
        return 'Added.'
      })
    })
    $('reminder-form').addEventListener('submit', (e) => {
      e.preventDefault()
      busy(e.submitter, $('rm-out'), async () => {
        await api('/api/schedule/reminders', { method: 'POST', body: {
          text: $('rm-text').value, due_at: $('rm-due').value, repeat: $('rm-repeat').value || null,
        } })
        e.target.reset()
        load()
        return 'Added.'
      })
    })
  },
  enter: load,
}

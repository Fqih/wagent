import { $, api, busy, el, store, when } from '../core.js'

const size = (n) => (n < 1048576 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1048576).toFixed(1)} MB`)

async function download(name, button) {
  button.disabled = true
  try {
    const res = await fetch(`${store.server}/api/backups/${name}`, { headers: { authorization: `Bearer ${store.token}` } })
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const url = URL.createObjectURL(await res.blob())
    el('a', { href: url, download: name }).click()
    setTimeout(() => URL.revokeObjectURL(url), 10000)
  } catch (err) {
    $('backup-msg').textContent = err.message
  } finally {
    button.disabled = false
  }
}

function render({ backups, settings }) {
  $('b-enabled').checked = settings.enabled
  $('b-hour').value = settings.hour
  $('b-keep').value = settings.keep
  $('backup-list').replaceChildren(...(backups.length
    ? backups.map((b) => {
      const dl = el('button', { type: 'button' }, 'Download')
      dl.addEventListener('click', () => download(b.name, dl))
      const del = el('button', { type: 'button', class: 'danger' }, 'Delete')
      del.addEventListener('click', async () => {
        try { render(await api(`/api/backups/${b.name}`, { method: 'DELETE' }).then(() => api('/api/backups'))) } catch (err) { $('backup-msg').textContent = err.message }
      })
      return el('li', { class: 'file' },
        el('div', { class: 'file-main' }, el('strong', {}, when(b.created)), el('span', { class: 'muted small' }, `${b.name} · ${size(b.size)}`)),
        el('div', { class: 'file-actions' }, dl, del))
    })
    : [el('li', { class: 'muted' }, 'No backups yet.')]))
}

export default {
  init() {
    $('backup-now').addEventListener('click', (e) => busy(e.target, $('backup-msg'), async () => {
      await api('/api/backups', { method: 'POST' })
      render(await api('/api/backups'))
      return 'Backup created.'
    }))
    $('backup-form').addEventListener('submit', (e) => {
      e.preventDefault()
      busy(e.submitter, $('backup-msg'), async () => {
        render(await api('/api/backups/settings', {
          method: 'PUT',
          body: { enabled: $('b-enabled').checked, hour: Number($('b-hour').value), keep: Number($('b-keep').value) },
        }))
        return 'Saved.'
      })
    })
  },
  async enter() {
    try { render(await api('/api/backups')) } catch (err) { $('backup-msg').textContent = err.message }
  },
}

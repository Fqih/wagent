import { $, api, el, store, when } from '../core.js'

let searchTimer = null

const size = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`)

async function download(f, button) {
  button.disabled = true
  try {
    const res = await fetch(`${store.server}/api/files/${f.id}/download`, { headers: { authorization: `Bearer ${store.token}` } })
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const url = URL.createObjectURL(await res.blob())
    el('a', { href: url, download: f.filename }).click()
    setTimeout(() => URL.revokeObjectURL(url), 10000)
  } catch (err) {
    $('files-msg').textContent = err.message
  } finally {
    button.disabled = false
  }
}

function row(f) {
  const actions = el('div', { class: 'file-actions' })
  const dl = el('button', { type: 'button' }, 'Download')
  dl.addEventListener('click', () => download(f, dl))
  const del = el('button', { type: 'button', class: 'danger' }, 'Delete')
  del.addEventListener('click', () => {
    const yes = el('button', { type: 'button', class: 'danger' }, 'Yes, delete')
    const no = el('button', { type: 'button' }, 'Cancel')
    yes.addEventListener('click', async () => {
      try { await api(`/api/files/${f.id}`, { method: 'DELETE' }); load() } catch (err) { $('files-msg').textContent = err.message }
    })
    no.addEventListener('click', () => actions.replaceChildren(dl, del))
    actions.replaceChildren(el('span', { class: 'small' }, 'Delete for good?'), yes, no)
  })
  actions.append(dl, del)
  return el('li', { class: 'file' },
    el('div', { class: 'file-main' },
      el('strong', { class: 'ellipsis' }, `#${f.id} ${f.filename}`),
      el('span', { class: 'muted small' }, [size(f.size), f.doc_period, when(f.created_at)].filter(Boolean).join(' · ')),
      f.caption ? el('span', { class: 'small ellipsis' }, f.caption) : null,
      f.snippet ? el('span', { class: 'muted small snippet' }, f.snippet.replace(/<\/?b>/g, '')) : null),
    f.sensitive ? el('span', { class: 'badge', 'data-state': 'pairing' }, 'sensitive') : null,
    actions)
}

async function load() {
  $('files-msg').textContent = ''
  try {
    const { files } = await api(`/api/files?q=${encodeURIComponent($('files-q').value)}`)
    $('files-list').replaceChildren(...(files.length
      ? files.map(row)
      : [el('li', { class: 'muted' }, $('files-q').value ? 'No matches.' : 'No files yet. Send the bot a document or photo.')]))
  } catch (err) {
    $('files-msg').textContent = err.message
  }
}

export default {
  init() {
    $('files-q').addEventListener('input', () => {
      clearTimeout(searchTimer)
      searchTimer = setTimeout(load, 300)
    })
  },
  enter: load,
}

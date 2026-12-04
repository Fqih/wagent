import { $, api, confirmInline, download, el, when } from '../core.js'

let searchTimer = null

const size = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`)

async function save(f, button) {
  button.disabled = true
  try {
    await download(`/api/files/${f.id}/download`, f.filename)
  } catch (err) {
    $('files-msg').textContent = err.message
  } finally {
    button.disabled = false
  }
}

function row(f) {
  const actions = el('div', { class: 'file-actions' })
  const dl = el('button', { type: 'button' }, 'Download')
  dl.addEventListener('click', () => save(f, dl))
  const del = el('button', { type: 'button', class: 'danger' }, 'Delete')
  del.addEventListener('click', () => confirmInline(actions, 'Delete for good?', 'Yes, delete', async () => {
    try { await api(`/api/files/${f.id}`, { method: 'DELETE' }); load() } catch (err) { $('files-msg').textContent = err.message }
  }))
  actions.append(dl, del)
  return el('li', { class: 'file' },
    el('div', { class: 'file-main' },
      el('strong', { class: 'ellipsis' }, `#${f.id} ${f.filename}`),
      el('span', { class: 'muted small' }, [size(f.size), f.alias, f.doc_period, ...(f.tags || []).map((t) => `#${t}`), when(f.created_at)].filter(Boolean).join(' · ')),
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

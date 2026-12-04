// wagent admin UI. Plain JS, no build step. Talks only to the server URL the user enters.
// Token lives in sessionStorage (gone when the tab closes); the server URL in localStorage.
'use strict'

const $ = (id) => document.getElementById(id)
const store = {
  get server() { return localStorage.getItem('wagent.server') || '' },
  set server(v) { localStorage.setItem('wagent.server', v) },
  get token() { return sessionStorage.getItem('wagent.token') || '' },
  set token(v) { v ? sessionStorage.setItem('wagent.token', v) : sessionStorage.removeItem('wagent.token') },
}
let numbers = []
let pollTimer = null

async function api(path, { method = 'GET', body } = {}) {
  const res = await fetch(store.server + path, {
    method,
    headers: { 'content-type': 'application/json', ...(store.token && { authorization: `Bearer ${store.token}` }) },
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = await res.json().catch(() => ({}))
  if (res.status === 401 && path !== '/api/login') signOut()
  if (!res.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg.replace(/^Value error, /, '')).join('; ') : data.detail
    throw new Error(detail || `HTTP ${res.status}`)
  }
  return data
}

function show(tab) {
  for (const id of ['connect', 'whatsapp', 'access', 'account']) $(id).hidden = id !== tab
  for (const b of document.querySelectorAll('.tab')) b.classList.toggle('active', b.dataset.tab === tab)
  $('nav').hidden = tab === 'connect'
  clearInterval(pollTimer)
  if (tab === 'whatsapp') { refreshStatus(); pollTimer = setInterval(refreshStatus, 5000) }
  if (tab === 'access') loadNumbers()
  if (tab === 'account') $('server-label').textContent = store.server || location.origin
}

function signOut() {
  store.token = ''
  show('connect')
}

// --- connect ---
// install.sh prints a link like /app/#server=https://host; take the URL from it once.
const linked = new URLSearchParams(location.hash.slice(1)).get('server')
if (linked && /^https?:\/\//.test(linked)) {
  store.server = linked.replace(/\/+$/, '')
  store.token = ''
  history.replaceState(null, '', location.pathname)
}
$('server').value = store.server || (location.protocol.startsWith('http') ? location.origin : '')
$('connect-form').addEventListener('submit', async (e) => {
  e.preventDefault()
  $('connect-error').textContent = ''
  store.server = $('server').value.replace(/\/+$/, '')
  try {
    const { token } = await api('/api/login', { method: 'POST', body: { password: $('password').value } })
    store.token = token
    $('password').value = ''
    show('whatsapp')
  } catch (err) {
    $('connect-error').textContent = err.message === 'Failed to fetch'
      ? 'Cannot reach the server. Check the URL, HTTPS, and that this site is in CORS_ORIGINS.'
      : err.message
  }
})

// --- whatsapp ---
const STATE_LABEL = {
  open: 'connected', unpaired: 'not linked', pairing: 'waiting for pairing', connecting: 'connecting',
  reconnecting: 'reconnecting', logged_out: 'logged out (link again)', stopped: 'stopped', starting: 'starting',
}
async function refreshStatus() {
  try {
    const s = await api('/api/wa/status')
    $('wa-state').textContent = STATE_LABEL[s.state] || s.state
    $('wa-state').dataset.state = s.state
    $('wa-me').textContent = s.me ? `as ${s.me.split(':')[0].split('@')[0]}` : ''
    $('wa-error').textContent = s.state === 'open' ? '' : (s.error || '')
    $('pair-form').hidden = s.state === 'open'
    if (s.state === 'open') $('pair-code').hidden = true
  } catch (err) {
    $('wa-state').textContent = 'unknown'
    $('wa-error').textContent = err.message
  }
}
$('pair-form').addEventListener('submit', async (e) => {
  e.preventDefault()
  const button = e.submitter
  button.disabled = true
  $('wa-error').textContent = ''
  try {
    const { code } = await api('/api/wa/pair', { method: 'POST', body: { phone: $('pair-phone').value } })
    $('pair-code-value').textContent = code
    $('pair-code').hidden = false
  } catch (err) {
    $('wa-error').textContent = err.message
  } finally {
    button.disabled = false
  }
})
$('logout-wa').addEventListener('click', () => { $('logout-confirm').hidden = false })
$('logout-no').addEventListener('click', () => { $('logout-confirm').hidden = true })
$('logout-yes').addEventListener('click', async () => {
  $('logout-confirm').hidden = true
  try { await api('/api/wa/logout', { method: 'POST' }) } catch (err) { $('wa-error').textContent = err.message }
  refreshStatus()
})

// --- access ---
function renderNumbers() {
  const list = $('numbers')
  list.replaceChildren(...numbers.map((n, i) => {
    const li = document.createElement('li')
    const label = document.createElement('span')
    label.textContent = `+${n}`
    const remove = document.createElement('button')
    remove.textContent = 'Remove'
    remove.addEventListener('click', () => { numbers.splice(i, 1); renderNumbers() })
    li.append(label, remove)
    return li
  }))
  if (!numbers.length) {
    const li = document.createElement('li')
    li.className = 'muted'
    li.textContent = 'No numbers yet: nobody can talk to the assistant.'
    list.append(li)
  }
}
async function loadNumbers() {
  try { ({ numbers } = await api('/api/whitelist')); renderNumbers() } catch (err) { $('access-msg').textContent = err.message }
}
$('number-form').addEventListener('submit', (e) => {
  e.preventDefault()
  const value = $('number').value.replace(/\D/g, '')
  if (value && !numbers.includes(value)) numbers.push(value)
  $('number').value = ''
  renderNumbers()
})
$('save-numbers').addEventListener('click', async () => {
  try {
    ({ numbers } = await api('/api/whitelist', { method: 'PUT', body: { numbers } }))
    renderNumbers()
    $('access-msg').textContent = 'Saved.'
  } catch (err) {
    $('access-msg').textContent = err.message
  }
})

// --- account ---
$('password-form').addEventListener('submit', async (e) => {
  e.preventDefault()
  try {
    await api('/api/password', { method: 'PUT', body: { current: $('pw-current').value, new: $('pw-new').value } })
    $('password-msg').textContent = 'Password changed.'
    e.target.reset()
  } catch (err) {
    $('password-msg').textContent = err.message
  }
})
$('sign-out').addEventListener('click', signOut)

for (const b of document.querySelectorAll('.tab')) b.addEventListener('click', () => show(b.dataset.tab))
show(store.token ? 'whatsapp' : 'connect')
if (linked) $('password').focus()

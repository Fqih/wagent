import { demoApi, isDemo } from './demo.js'

// Shared helpers: storage, API client, tiny DOM helpers. No framework, no build step.
// Token lives in sessionStorage (gone when the tab closes); the server URL in localStorage.

export const $ = (id) => document.getElementById(id)

export const store = {
  get server() { return localStorage.getItem('wagent.server') || '' },
  set server(v) { localStorage.setItem('wagent.server', v) },
  get token() { return sessionStorage.getItem('wagent.token') || '' },
  set token(v) { v ? sessionStorage.setItem('wagent.token', v) : sessionStorage.removeItem('wagent.token') },
}

let onUnauthorized = () => {}
export const setUnauthorizedHandler = (fn) => { onUnauthorized = fn }
export const signOut = () => onUnauthorized()

export async function api(path, { method = 'GET', body } = {}) {
  if (isDemo) return demoApi(path, { method })
  const res = await fetch(store.server + path, {
    method,
    headers: { 'content-type': 'application/json', ...(store.token && { authorization: `Bearer ${store.token}` }) },
    body: body ? JSON.stringify(body) : undefined,
  })
  const data = await res.json().catch(() => ({}))
  if (res.status === 401 && path !== '/api/login') onUnauthorized()
  if (!res.ok) {
    const detail = Array.isArray(data.detail)
      ? data.detail.map((d) => d.msg.replace(/^Value error, /, '')).join('; ')
      : data.detail
    throw new Error(detail || `HTTP ${res.status}`)
  }
  return data
}

// el('li', { class: 'x', onclick }, 'text', child) -- text is always set as text, never HTML.
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag)
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue
    if (k.startsWith('on')) node.addEventListener(k.slice(2), v)
    else if (k === 'class') node.className = v
    else node.setAttribute(k, v === true ? '' : v)
  }
  node.append(...children.filter((c) => c != null && c !== false))
  return node
}

export const phone = (jid) => (jid ? `+${jid.split(':')[0].split('@')[0]}` : '')

export function when(iso) {
  if (!iso) return ''
  const d = new Date(iso)
  const sameDay = d.toDateString() === new Date().toDateString()
  return sameDay
    ? d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
    : d.toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

// Runs an async action from a button: disables it, shows errors/success in `out`.
export async function busy(button, out, action) {
  button.disabled = true
  if (out) { out.textContent = ''; out.classList.remove('error') }
  try {
    const message = await action()
    if (out && message) out.textContent = message
  } catch (err) {
    if (out) { out.textContent = err.message; out.classList.add('error') }
  } finally {
    button.disabled = false
  }
}

export const WA_STATE = {
  open: 'connected', unpaired: 'not linked', pairing: 'waiting for pairing', connecting: 'connecting',
  reconnecting: 'reconnecting', logged_out: 'logged out', stopped: 'stopped', starting: 'starting',
  error: 'error', unreachable: 'gateway unreachable',
}

// Fetch an authenticated file and hand it to the browser as a download.
export async function download(path, filename) {
  if (isDemo) throw new Error('Downloads are not available in the demo.')
  const res = await fetch(store.server + path, { headers: { authorization: `Bearer ${store.token}` } })
  if (!res.ok) throw new Error(`HTTP ${res.status}`)
  const url = URL.createObjectURL(await res.blob())
  el('a', { href: url, download: filename }).click()
  setTimeout(() => URL.revokeObjectURL(url), 10000)
}

// Swap a row's buttons for "question  Yes  Cancel"; Cancel puts the old buttons back.
export function confirmInline(box, question, yesLabel, onYes) {
  const before = [...box.childNodes]
  const yes = el('button', { type: 'button', class: 'danger' }, yesLabel)
  const no = el('button', { type: 'button' }, 'Cancel')
  yes.addEventListener('click', () => { yes.disabled = true; onYes() })
  no.addEventListener('click', () => box.replaceChildren(...before))
  box.replaceChildren(el('span', { class: 'small' }, question), yes, no)
}

export const rupiah = (n) => `Rp${new Intl.NumberFormat('id-ID').format(n)}`

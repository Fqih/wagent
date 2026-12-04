// Entry point: connect/sign-in screen and hash routing between pages (#/overview, #/assistant, ...).
import { $, api, el, store, setUnauthorizedHandler } from './core.js'
import { isDemo } from './demo.js'
import overview from './pages/overview.js'
import chats from './pages/chats.js'
import files from './pages/files.js'
import schedule from './pages/schedule.js'
import finance from './pages/finance.js'
import assistant from './pages/assistant.js'
import whatsapp from './pages/whatsapp.js'
import access from './pages/access.js'
import account from './pages/account.js'
import system from './pages/system.js'

const pages = { overview, chats, schedule, finance, files, assistant, whatsapp, access, system, account }
let current = null

// install.sh prints a link like /app/#server=https://host; take the URL from it once.
const linked = new URLSearchParams(location.hash.slice(1)).get('server')
if (linked && /^https?:\/\//.test(linked)) {
  store.server = linked.replace(/\/+$/, '')
  store.token = ''
  history.replaceState(null, '', location.pathname)
}

if (isDemo) {
  store.token = 'demo'
  document.querySelector('main').prepend(el('p', { class: 'demo-banner' },
    'Demo with made-up data. Nothing is saved. ', el('a', { href: '../#install' }, 'Install wagent →')))
}

function route() {
  current?.leave?.()
  current = null
  const signedIn = Boolean(store.token)
  $('connect').hidden = signedIn
  $('shell').hidden = !signedIn
  if (!signedIn) return
  const name = location.hash.replace(/^#\/?/, '') || 'overview'
  const page = pages[name] ? name : 'overview'
  for (const id of Object.keys(pages)) $(id).hidden = id !== page
  for (const a of document.querySelectorAll('#nav a')) a.classList.toggle('active', a.getAttribute('href') === `#/${page}`)
  current = pages[page]
  current.enter()
}

function signOut() {
  if (isDemo) return
  store.token = ''
  route()
}
setUnauthorizedHandler(signOut)

$('server').value = store.server || (location.protocol.startsWith('http') ? location.origin : '')
$('connect-form').addEventListener('submit', async (e) => {
  e.preventDefault()
  $('connect-error').textContent = ''
  store.server = $('server').value.replace(/\/+$/, '')
  try {
    const { token } = await api('/api/login', { method: 'POST', body: { password: $('password').value } })
    store.token = token
    $('password').value = ''
    route()
  } catch (err) {
    $('connect-error').textContent = err.message === 'Failed to fetch'
      ? 'Cannot reach the server. Check the URL, HTTPS, and that this site is in CORS_ORIGINS.'
      : err.message
  }
})

for (const page of Object.values(pages)) page.init?.()
window.addEventListener('hashchange', route)
route()
if (linked && !store.token) $('password').focus()

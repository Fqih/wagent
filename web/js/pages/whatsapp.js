import { $, api, phone, WA_STATE } from '../core.js'

let timer = null

async function refresh() {
  try {
    const s = await api('/api/wa/status')
    $('wa-state').textContent = WA_STATE[s.state] || s.state
    $('wa-state').dataset.state = s.state
    $('wa-me').textContent = s.me ? `as ${phone(s.me)}` : ''
    $('wa-error').textContent = s.state === 'open' ? '' : (s.error || '')
    $('pair-form').hidden = s.state === 'open'
    if (s.state === 'open') $('pair-code').hidden = true
  } catch (err) {
    $('wa-state').textContent = 'unknown'
    $('wa-error').textContent = err.message
  }
}

export default {
  init() {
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
      refresh()
    })
  },
  enter() {
    refresh()
    timer = setInterval(refresh, 5000)
  },
  leave() {
    clearInterval(timer)
  },
}

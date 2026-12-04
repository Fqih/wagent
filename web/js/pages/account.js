import { $, api, signOut, store } from '../core.js'

export default {
  init() {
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
  },
  enter() {
    $('server-label').textContent = store.server || location.origin
  },
}

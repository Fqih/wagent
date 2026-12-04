import { $, api, el } from '../core.js'

let numbers = []

function render() {
  const items = numbers.map((n, i) => el('li', {},
    el('span', {}, `+${n}`),
    el('button', { onclick: () => { numbers.splice(i, 1); render() } }, 'Remove')))
  $('numbers').replaceChildren(...(items.length
    ? items
    : [el('li', { class: 'muted' }, 'No numbers yet: nobody can talk to the assistant.')]))
}

export default {
  init() {
    $('number-form').addEventListener('submit', (e) => {
      e.preventDefault()
      const value = $('number').value.replace(/\D/g, '')
      if (value && !numbers.includes(value)) numbers.push(value)
      $('number').value = ''
      render()
    })
    $('save-numbers').addEventListener('click', async () => {
      try {
        ({ numbers } = await api('/api/whitelist', { method: 'PUT', body: { numbers } }))
        render()
        $('access-msg').textContent = 'Saved.'
      } catch (err) {
        $('access-msg').textContent = err.message
      }
    })
  },
  async enter() {
    $('access-msg').textContent = ''
    try {
      ({ numbers } = await api('/api/whitelist'))
      render()
    } catch (err) {
      $('access-msg').textContent = err.message
    }
  },
}

import { $, api, el, phone, when } from '../core.js'

let selected = null
let oldest = null

function bubble(m) {
  return el('li', { class: `bubble ${m.role}` },
    el('span', { class: 'msg-text' }, m.content),
    el('span', { class: 'bubble-time' }, when(m.created_at)))
}

async function open(jid, more = false) {
  selected = jid
  for (const b of document.querySelectorAll('#chat-list button')) b.classList.toggle('active', b.dataset.jid === jid)
  const before = more && oldest ? `?before=${oldest}` : ''
  const { messages, more: hasMore } = await api(`/api/chats/${encodeURIComponent(jid)}${before}`)
  const list = $('chat-messages')
  const items = messages.map(bubble)
  if (more) list.prepend(...items)
  else list.replaceChildren(...items)
  oldest = messages[0]?.id ?? oldest
  $('chat-more').hidden = !hasMore
  $('chat-title').textContent = phone(jid)
  if (!more) list.scrollTop = list.scrollHeight
}

export default {
  init() {
    $('chat-more').addEventListener('click', () => open(selected, true))
  },
  async enter() {
    $('chats-error').textContent = ''
    try {
      const { chats } = await api('/api/chats')
      $('chat-list').replaceChildren(...(chats.length
        ? chats.map((c) => el('li', {}, el('button', { 'data-jid': c.jid, onclick: () => open(c.jid) },
          el('strong', {}, phone(c.jid)),
          el('span', { class: 'muted small ellipsis' }, c.last_message),
          el('span', { class: 'muted small' }, `${c.messages} messages · ${when(c.last_at)}`))))
        : [el('li', { class: 'muted' }, 'No conversations yet.')]))
      if (chats.length) await open(selected && chats.some((c) => c.jid === selected) ? selected : chats[0].jid)
    } catch (err) {
      $('chats-error').textContent = err.message
    }
  },
}

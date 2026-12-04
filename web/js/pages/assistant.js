import { $, api, busy, el } from '../core.js'

const draftLLM = () => ({ base_url: $('llm-url').value, model: $('llm-model').value, api_key: $('llm-key').value })
const draftPersona = () => ({
  name: $('p-name').value,
  style: $('p-style').value,
  language: $('p-language').value || 'auto',
  timezone: $('p-timezone').value,
  prompt: $('p-prompt').value,
})

function fill({ llm, persona, media, summary }) {
  $('s-enabled').checked = summary.enabled
  $('s-hour').value = summary.hour
  $('s-language').value = summary.language
  $('m-voice').checked = media.voice
  $('m-voice-model').value = media.voice_model
  $('m-voice-url').value = media.voice_base_url
  $('m-voice-key').value = ''
  $('m-voice-key').placeholder = media.voice_key_hint ? `saved (${media.voice_key_hint}); leave empty to keep` : 'only for a separate URL'
  $('m-receipts').checked = media.receipts
  $('m-vision-model').value = media.vision_model
  $('llm-url').value = llm.base_url
  $('llm-model').value = llm.model
  $('llm-key').value = ''
  $('llm-key').placeholder = llm.key_hint ? `saved (${llm.key_hint}); leave empty to keep` : 'none'
  $('llm-badge').textContent = llm.configured ? 'connected' : 'not set up'
  $('llm-badge').dataset.state = llm.configured ? 'open' : 'unpaired'
  $('p-name').value = persona.name
  $('p-style').value = persona.style
  $('p-language').value = persona.language
  // a fresh install has UTC; suggest the browser's zone until the owner saves
  $('p-timezone').value = persona.timezone === 'UTC' ? Intl.DateTimeFormat().resolvedOptions().timeZone : persona.timezone
  $('p-prompt').value = persona.prompt
}

export default {
  init() {
    const zones = Intl.supportedValuesOf?.('timeZone') || []
    $('timezones').replaceChildren(...zones.map((z) => el('option', { value: z })))

    $('llm-load').addEventListener('click', (e) => busy(e.target, $('llm-msg'), async () => {
      const { models } = await api('/api/assistant/models', { method: 'POST', body: draftLLM() })
      $('models').replaceChildren(...models.map((m) => el('option', { value: m })))
      return `${models.length} models found. Pick one in the Model field.`
    }))
    $('llm-test').addEventListener('click', (e) => busy(e.target, $('llm-msg'), async () => {
      const { reply, ms } = await api('/api/assistant/test', { method: 'POST', body: draftLLM() })
      return `Works: "${reply}" in ${ms} ms.`
    }))
    $('llm-form').addEventListener('submit', (e) => {
      e.preventDefault()
      busy(e.submitter, $('llm-msg'), async () => {
        fill(await api('/api/assistant/llm', { method: 'PUT', body: draftLLM() }))
        return 'Saved.'
      })
    })
    $('persona-form').addEventListener('submit', (e) => {
      e.preventDefault()
      busy(e.submitter, $('persona-msg'), async () => {
        fill(await api('/api/assistant/persona', { method: 'PUT', body: draftPersona() }))
        return 'Saved. New messages use this personality.'
      })
    })
    $('media-form').addEventListener('submit', (e) => {
      e.preventDefault()
      busy(e.submitter, $('media-msg'), async () => {
        fill(await api('/api/assistant/media', { method: 'PUT', body: {
          voice: $('m-voice').checked, voice_model: $('m-voice-model').value,
          voice_base_url: $('m-voice-url').value, voice_api_key: $('m-voice-key').value,
          receipts: $('m-receipts').checked, vision_model: $('m-vision-model').value,
        } }))
        return 'Saved.'
      })
    })
    $('summary-form').addEventListener('submit', (e) => {
      e.preventDefault()
      busy(e.submitter, $('summary-msg'), async () => {
        fill(await api('/api/assistant/summary', { method: 'PUT', body: {
          enabled: $('s-enabled').checked, hour: Number($('s-hour').value), language: $('s-language').value,
        } }))
        return 'Saved.'
      })
    })
    const showSummary = (path, done) => (e) => busy(e.target, $('summary-msg'), async () => {
      const { text } = await api(path, { method: 'POST' })
      $('summary-preview').textContent = text
      $('summary-preview').hidden = false
      return done
    })
    $('s-preview').addEventListener('click', showSummary('/api/assistant/summary/preview', ''))
    $('s-send').addEventListener('click', showSummary('/api/assistant/summary/send', 'Sent to your WhatsApp.'))
    $('p-preview').addEventListener('click', (e) => busy(e.target, $('persona-msg'), async () => {
      const { prompt } = await api('/api/assistant/preview', { method: 'POST', body: draftPersona() })
      $('prompt-preview').textContent = prompt
      $('prompt-preview').hidden = false
    }))
  },
  async enter() {
    $('prompt-preview').hidden = true
    $('summary-preview').hidden = true
    try {
      fill(await api('/api/assistant'))
    } catch (err) {
      $('llm-msg').textContent = err.message
    }
  },
}

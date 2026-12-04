// Demo mode (/app/?demo): the dashboard runs on made-up data in the browser. No server, nothing is saved.
const ME = '6281234567890@s.whatsapp.net'
const BOT = '6289876543210@s.whatsapp.net'
const TZ = 'Asia/Jakarta'
const now = Date.now()
const ago = (minutes) => new Date(now - minutes * 60000).toISOString()
const ahead = (minutes) => new Date(now + minutes * 60000).toISOString()
const month = new Date().toISOString().slice(0, 7)
const day = (d, h = 12) => `${month}-${String(d).padStart(2, '0')}T${String(h).padStart(2, '0')}:00:00+07:00`
const today = Math.max(1, new Date().getDate())

const conversation = [
  ['user', 'makan siang nasi padang 35rb', 95],
  ['assistant', 'Dicatat: pengeluaran *Rp35.000* · makan (nasi padang).', 95],
  ['user', 'besok jam 10 rapat sama Budi, ingetin sejam sebelumnya', 60],
  ['assistant', 'Siap. *Rapat sama Budi* besok 10:00, aku ingetin jam 09:00.', 60],
  ['user', 'kirimin slip gaji bulan lalu', 30],
  ['assistant', 'Ini slip gaji bulan lalu.\n[file slip-gaji-nov.pdf]', 30],
  ['user', 'sisa budget makan bulan ini?', 5],
  ['assistant', 'Budget makan Rp1.500.000, terpakai Rp642.000 (42%). Sisa *Rp858.000*.', 5],
]
const messages = conversation.map(([role, content, minutes], i) => ({ id: i + 1, jid: ME, role, content, created_at: ago(minutes) }))

const transactions = [
  [1, 'out', 35000, 'makan', 'nasi padang', day(today, 12)],
  [2, 'out', 120000, 'transport', 'bensin', day(today, 8)],
  [3, 'in', 8500000, 'gaji', '', day(1, 9)],
  [4, 'out', 18000, 'makan', 'kopi', day(Math.max(1, today - 1), 9)],
  [5, 'out', 412500, 'tagihan', 'listrik', day(Math.min(today, 2), 19)],
  [6, 'out', 589000, 'makan', 'belanja bulanan', day(Math.min(today, 3), 18)],
  [7, 'out', 51600, 'belanja', 'INDOMARET', day(Math.min(today, 3), 19)],
].map(([id, type, amount_idr, category, note, occurred_at]) => ({ id, type, amount_idr, category, note, occurred_at, source: id === 7 ? 'ocr' : 'manual' }))

function finance() {
  const sum = (rows, type) => rows.filter((t) => t.type === type).reduce((a, t) => a + t.amount_idr, 0)
  const group = (keyOf) => Object.values(transactions.reduce((acc, t) => {
    const key = keyOf(t)
    acc[key] ||= { key, income: 0, expense: 0, count: 0 }
    acc[key][t.type === 'in' ? 'income' : 'expense'] += t.amount_idr
    acc[key].count += 1
    return acc
  }, {}))
  const spent = (c) => transactions.filter((t) => t.type === 'out' && t.category === c).reduce((a, t) => a + t.amount_idr, 0)
  return {
    period: month, timezone: TZ,
    total: { income: sum(transactions, 'in'), expense: sum(transactions, 'out'), count: transactions.length },
    by_category: group((t) => t.category).sort((a, b) => b.expense - a.expense),
    by_day: group((t) => t.occurred_at.slice(0, 10)),
    budgets: [{ category: 'makan', limit_idr: 1500000, spent: spent('makan') }, { category: 'transport', limit_idr: 100000, spent: spent('transport') }],
    transactions: [...transactions].sort((a, b) => b.occurred_at.localeCompare(a.occurred_at)),
  }
}

const hourly = Array.from({ length: 24 }, (_, i) => {
  const busy = [7, 8, 12, 13, 19, 20, 21].includes(new Date(now - (23 - i) * 3600000).getHours())
  const received = busy ? 2 + (i % 3) : i % 4 === 0 ? 1 : 0
  return { hour: new Date(now - (23 - i) * 3600000).toISOString(), received, sent: received }
})

const FIXTURES = {
  '/api/overview': () => ({
    whatsapp: { state: 'open', me: BOT },
    assistant: { name: 'Arka', model: 'openai/gpt-4.1-mini', configured: true },
    allowed_numbers: 1, timezone: TZ,
    stats: { received_today: 14, sent_today: 15, total: 412, last_received: ago(5) },
    replies_24h: { replies: 31, errors: 0, avg_ms: 1840, p95_ms: 3900, last_error: null },
    hourly, recent: [...messages].reverse(),
    last_backup: { name: 'wagent-demo.tar.gz', created: ago(600), size: 4200000 },
  }),
  '/api/chats': () => ({ chats: [{ jid: ME, messages: 412, last_at: ago(5), last_message: messages.at(-1).content }] }),
  '/api/chats/': () => ({ messages, more: false }),
  '/api/schedule': () => ({
    timezone: TZ,
    events: [
      { id: 1, jid: ME, title: 'Rapat sama Budi', start_at: ahead(60 * 24), notes: '' },
      { id: 2, jid: ME, title: 'Dentist', start_at: ahead(60 * 72), notes: 'bawa kartu BPJS' },
    ],
    reminders: [
      { id: 1, text: 'Rapat sama Budi', due_at: ahead(60 * 23), repeat: null, status: 'pending', attempts: 0 },
      { id: 2, text: 'minum obat', due_at: ahead(180), repeat: 'daily', status: 'pending', attempts: 0 },
      { id: 3, text: 'bayar kos', due_at: ago(60 * 24 * 3), repeat: 'monthly', status: 'sent', attempts: 1 },
    ],
  }),
  '/api/finance': finance,
  '/api/files': () => ({ files: [
    { id: 3, filename: 'slip-gaji-nov.pdf', size: 182000, doc_period: '2025-11', alias: 'slip gaji', tags: ['gaji'], caption: 'slip gaji nov', created_at: ago(60 * 24 * 20), sensitive: false },
    { id: 2, filename: 'struk.jpg', size: 96000, doc_period: null, alias: '', tags: [], caption: 'struk', created_at: ago(60 * 24), sensitive: false },
    { id: 1, filename: 'ktp.jpg', size: 240000, doc_period: null, alias: 'KTP', tags: ['identitas'], caption: 'ktp #sensitive', created_at: ago(60 * 24 * 40), sensitive: true },
  ] }),
  '/api/assistant': () => ({
    llm: { base_url: 'https://openrouter.ai/api/v1', model: 'openai/gpt-4.1-mini', key_hint: 'sk-…demo', configured: true },
    persona: { name: 'Arka', prompt: 'Call me Boss.', language: 'auto', style: 'casual', timezone: TZ },
    styles: ['casual', 'formal', 'concise', 'custom'],
    summary: { enabled: true, hour: 7, language: 'id' },
    media: { voice: true, voice_model: 'whisper-large-v3-turbo', voice_base_url: 'https://api.groq.com/openai/v1', voice_key_hint: 'gsk…demo', receipts: true, vision_model: '' },
  }),
  '/api/whitelist': () => ({ numbers: ['6281234567890'] }),
  '/api/wa/status': () => ({ state: 'open', me: BOT }),
  '/api/backups': () => ({
    backups: [{ name: 'wagent-demo.tar.gz', created: ago(600), size: 4200000 }],
    settings: { enabled: true, hour: 3, keep: 7 },
  }),
}

export const isDemo = new URLSearchParams(location.search).has('demo')

export async function demoApi(path, { method = 'GET' } = {}) {
  if (path === '/api/login') return { token: 'demo' }
  if (method !== 'GET') throw new Error('This is the demo: nothing is saved. Install wagent to use it for real.')
  const route = path.split('?')[0]
  const fixture = FIXTURES[route] || (route.startsWith('/api/chats/') && FIXTURES['/api/chats/'])
  if (!fixture) throw new Error('Not available in the demo.')
  return structuredClone(fixture())
}

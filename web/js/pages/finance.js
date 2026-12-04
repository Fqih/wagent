import { $, api, busy, confirmInline, download, el, rupiah } from '../core.js'

let tz = 'UTC'

const day = (iso) => new Date(iso).toLocaleString([], { timeZone: tz, day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
const query = () => ($('fin-period').value ? `?period=${$('fin-period').value}` : '')
const fail = (err) => { $('finance-msg').textContent = err.message }

function tile(cls, label, ...body) {
  return el('section', { class: `tile ${cls}` }, el('h2', { class: 'tile-label' }, label), ...body)
}

function metric(value, state) {
  return el('p', { class: 'metric', 'data-state': state }, value)
}

function hbar(label, value, ratio, over) {
  const fill = el('div', { class: `hbar-fill${over ? ' over' : ''}` })
  fill.style.width = `${Math.min(100, Math.round(ratio * 100))}%`
  return el('li', {},
    el('div', { class: 'hbar-head' }, el('span', { class: 'ellipsis' }, label), el('span', { class: 'muted' }, value)),
    el('div', { class: 'hbar' }, fill))
}

function daysTile(data) {
  const [year, month] = data.period.split('-').map(Number)
  const count = new Date(year, month, 0).getDate()
  const spent = Object.fromEntries(data.by_day.map((d) => [Number(d.key.slice(8)), d.expense]))
  const max = Math.max(1, ...Object.values(spent))
  const bars = Array.from({ length: count }, (_, i) => {
    const value = spent[i + 1] || 0
    const bar = el('div', { class: 'bar', title: `${i + 1}: ${rupiah(value)}` }, el('span', { class: 'bar-in' }))
    bar.firstChild.style.height = `${(value / max) * 100}%`
    return bar
  })
  const chart = el('div', { class: 'chart days' }, ...bars)
  chart.style.setProperty('--cols', count)
  return tile('span-4', 'Spending per day', chart)
}

function categoriesTile(data) {
  const rows = data.by_category.filter((c) => c.expense > 0)
  const max = Math.max(1, ...rows.map((c) => c.expense))
  return tile('span-2', 'Spending by category', rows.length
    ? el('ul', { class: 'hbars' }, ...rows.map((c) => hbar(c.key, rupiah(c.expense), c.expense / max)))
    : el('p', { class: 'muted' }, 'No expenses this month.'))
}

function budgetsTile(data) {
  const rows = data.budgets.map((b) => {
    const item = hbar(b.category, `${rupiah(b.spent)} / ${rupiah(b.limit_idr)}`, b.spent / b.limit_idr, b.spent > b.limit_idr)
    const box = el('div', { class: 'file-actions' })
    const del = el('button', { type: 'button', class: 'danger small' }, 'Remove')
    del.addEventListener('click', () => confirmInline(box, 'Remove budget?', 'Yes', async () => {
      try { await api(`/api/finance/budgets/${encodeURIComponent(b.category)}`, { method: 'DELETE' }); load() } catch (err) { fail(err) }
    }))
    box.append(del)
    item.append(box)
    return item
  })
  return tile('span-2', 'Budgets', rows.length ? el('ul', { class: 'hbars' }, ...rows)
    : el('p', { class: 'muted' }, 'No budgets yet. Add one below.'))
}

function transactionsTile(data) {
  const rows = data.transactions.map((t) => {
    const box = el('div', { class: 'file-actions' })
    const del = el('button', { type: 'button', class: 'danger' }, 'Delete')
    del.addEventListener('click', () => confirmInline(box, 'Delete?', 'Yes', async () => {
      try { await api(`/api/finance/transactions/${t.id}`, { method: 'DELETE' }); load() } catch (err) { fail(err) }
    }))
    box.append(del)
    return el('li', { class: 'file' },
      el('div', { class: 'file-main' },
        el('strong', { class: t.type === 'in' ? 'amount-in' : 'amount-out' }, `${t.type === 'in' ? '+' : '−'}${rupiah(t.amount_idr)}`),
        el('span', { class: 'muted small' }, [t.category, t.note, day(t.occurred_at), t.source === 'ocr' ? 'from receipt' : null].filter(Boolean).join(' · '))),
      box)
  })
  return tile('span-4', `Transactions · ${data.total.count}`, rows.length ? el('ul', { class: 'files' }, ...rows)
    : el('p', { class: 'muted' }, 'Nothing this month. Tell the bot "makan siang 35rb" to record an expense.'))
}

async function load() {
  $('finance-msg').textContent = ''
  try {
    const data = await api(`/api/finance${query()}`)
    tz = data.timezone
    const { income, expense } = data.total
    $('tx-categories').replaceChildren(...data.by_category.map((c) => el('option', { value: c.key })))
    $('finance-grid').replaceChildren(
      tile('', 'Income', metric(rupiah(income))),
      tile('', 'Expenses', metric(rupiah(expense))),
      tile('', 'Net', metric(rupiah(income - expense), income - expense < 0 ? 'neg' : null)),
      tile('', 'Transactions', metric(String(data.total.count))),
      daysTile(data), categoriesTile(data), budgetsTile(data), transactionsTile(data))
  } catch (err) {
    fail(err)
  }
}

function submit(form, out, action) {
  form.addEventListener('submit', (e) => {
    e.preventDefault()
    busy(e.submitter, out, async () => {
      await action()
      form.reset()
      load()
      return 'Saved.'
    })
  })
}

export default {
  init() {
    const now = new Date()
    $('fin-period').value = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`
    $('fin-period').addEventListener('change', load)
    $('fin-export').addEventListener('click', (e) => busy(e.target, $('finance-msg'), () =>
      download(`/api/finance/export.csv${query()}`, `wagent-${$('fin-period').value || 'month'}.csv`)))
    submit($('tx-form'), $('tx-out'), () => api('/api/finance/transactions', { method: 'POST', body: {
      type: $('tx-type').value, amount_idr: Number($('tx-amount').value), category: $('tx-category').value,
      note: $('tx-note').value, occurred_at: $('tx-date').value || null,
    } }))
    submit($('budget-form'), $('bg-out'), () => api('/api/finance/budgets', { method: 'PUT', body: {
      category: $('bg-category').value, limit_idr: Number($('bg-limit').value),
    } }))
  },
  enter: load,
}

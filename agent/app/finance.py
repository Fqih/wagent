"""Money: integer rupiah only. Every total is computed in SQL and formatted by code, so the model
only repeats numbers it was handed."""
from datetime import datetime

from app import agent, db, fmt, pending

GROUPS = {"category": "category", "day": "(occurred_at AT TIME ZONE $5::text)::date::text", "none": "'total'"}


def amount(value) -> int:
    """Whole rupiah. Accepts 25000, "25000", "25.000", "25,000"; rejects fractions and non-positive."""
    if isinstance(value, bool):
        raise ValueError("amount must be a number")
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError("amount must be whole rupiah")
        value = int(value)
    if isinstance(value, str):
        digits = value.replace("Rp", "").replace("rp", "").replace(".", "").replace(",", "").strip()
        if not digits.isdigit():
            raise ValueError(f"not an amount: {value!r}")
        value = int(digits)
    if not isinstance(value, int) or value <= 0:
        raise ValueError("amount must be a positive whole number of rupiah")
    return value


async def month_range(period: str | None) -> tuple[str, datetime, datetime]:
    """'2026-11' (default: this month) -> start and end of that month in the owner's time zone."""
    tz = await fmt.tz()
    if not period:
        period = datetime.now(tz).strftime("%Y-%m")
    try:
        start = datetime.strptime(period, "%Y-%m").replace(tzinfo=tz)
    except ValueError as err:
        raise ValueError(f"period must be YYYY-MM, got {period!r}") from err
    end = start.replace(year=start.year + start.month // 12, month=start.month % 12 + 1)
    return period, start, end


async def _range(from_: str | None, to: str | None) -> tuple[datetime, datetime]:
    if not from_ and not to:
        _, start, end = await month_range(None)
        return start, end
    return (await fmt.parse_when(from_ or "2000-01-01"), await fmt.parse_when(to or "2100-01-01"))


def _category(value: str) -> str:
    value = value.strip().lower()
    if not value:
        raise ValueError("category is required")
    return value[:50]


# --- tools ---

async def add_transaction(jid: str, type: str, amount_idr, category: str, note: str = "",
                          occurred_at: str | None = None, source: str = "manual", file_id: int | None = None):
    if type not in ("in", "out"):
        raise ValueError("type must be 'in' (income) or 'out' (expense)")
    value = amount(amount_idr)
    when = await fmt.parse_when(occurred_at) if occurred_at else datetime.now(await fmt.tz())
    row = await db.pool().fetchrow(
        "INSERT INTO transactions (jid, type, amount_idr, category, note, occurred_at, source, file_id)"
        " VALUES ($1, $2, $3, $4, $5, $6, $7, $8) RETURNING id",
        jid, type, value, _category(category), note.strip(), when, source, file_id)
    return {"recorded": {"id": row["id"], "type": "income" if type == "in" else "expense", "amount": fmt.idr(value),
                         "category": _category(category), "note": note, "date": await fmt.local(when)},
            "note": "Echo these exact values to the owner so they can spot a mistake."}


async def query_transactions(jid: str, from_: str | None = None, to: str | None = None,
                             category: str | None = None, type: str | None = None, limit: int = 20):
    start, end = await _range(from_, to)
    rows = await db.pool().fetch(
        "SELECT id, type, amount_idr, category, note, occurred_at FROM transactions"
        " WHERE jid = $1 AND occurred_at >= $2 AND occurred_at < $3"
        " AND ($4::text IS NULL OR category = $4) AND ($5::text IS NULL OR type = $5)"
        " ORDER BY occurred_at DESC, id DESC LIMIT $6",
        jid, start, end, category and _category(category), type, max(1, min(int(limit), 50)))
    return {"transactions": [{"id": r["id"], "type": r["type"], "amount": fmt.idr(r["amount_idr"]),
                              "category": r["category"], "note": r["note"], "date": await fmt.local(r["occurred_at"])}
                             for r in rows]}


async def totals(jid: str | None, start: datetime, end: datetime, group_by: str = "none",
                 category: str | None = None) -> list[dict]:
    """Sums per group, as integers. Shared by the tool and the dashboard (jid None = every chat)."""
    key = GROUPS[group_by]
    rows = await db.pool().fetch(
        f"SELECT {key} AS key,"
        " coalesce(sum(amount_idr) FILTER (WHERE type = 'in'), 0)::bigint AS income,"
        " coalesce(sum(amount_idr) FILTER (WHERE type = 'out'), 0)::bigint AS expense,"
        " count(*) AS count"
        " FROM transactions WHERE ($1::text IS NULL OR jid = $1) AND occurred_at >= $2 AND occurred_at < $3"
        " AND ($4::text IS NULL OR category = $4)"
        f" GROUP BY 1 ORDER BY {'expense DESC' if group_by == 'category' else '1'}",
        jid, start, end, category, *([str(await fmt.tz())] if group_by == "day" else []))
    return [dict(r) for r in rows]


async def sum_transactions(jid: str, from_: str | None = None, to: str | None = None,
                           group_by: str = "none", category: str | None = None):
    if group_by not in GROUPS:
        raise ValueError("group_by must be category, day or none")
    start, end = await _range(from_, to)
    rows = await totals(jid, start, end, group_by, category and _category(category))
    return {"from": await fmt.local(start), "to": await fmt.local(end),
            "groups": [{group_by if group_by != "none" else "total": r["key"], "income": fmt.idr(r["income"]),
                        "expense": fmt.idr(r["expense"]), "net": fmt.idr(r["income"] - r["expense"]),
                        "transactions": r["count"]} for r in rows] or "no transactions in this range"}


async def set_budget(jid: str, category: str, limit_idr):
    value = amount(limit_idr)
    await db.pool().execute(
        "INSERT INTO budgets (jid, category, limit_idr) VALUES ($1, $2, $3)"
        " ON CONFLICT (jid, category) DO UPDATE SET limit_idr = $3, updated_at = now()",
        jid, _category(category), value)
    return {"budget": {"category": _category(category), "monthly_limit": fmt.idr(value)}}


async def budgets(jid: str | None, period: str | None) -> tuple[str, list[dict]]:
    period, start, end = await month_range(period)
    rows = await db.pool().fetch(
        "SELECT b.category, b.limit_idr, coalesce(sum(t.amount_idr), 0)::bigint AS spent FROM budgets b"
        " LEFT JOIN transactions t ON t.jid = b.jid AND t.category = b.category AND t.type = 'out'"
        " AND t.occurred_at >= $2 AND t.occurred_at < $3"
        " WHERE ($1::text IS NULL OR b.jid = $1) GROUP BY b.category, b.limit_idr ORDER BY b.category", jid, start, end)
    return period, [dict(r) for r in rows]


async def budget_status(jid: str, period: str | None = None):
    period, rows = await budgets(jid, period)
    if not rows:
        return {"period": period, "budgets": "no budgets set"}
    return {"period": period, "budgets": [
        {"category": r["category"], "limit": fmt.idr(r["limit_idr"]), "spent": fmt.idr(r["spent"]),
         "left": fmt.idr(r["limit_idr"] - r["spent"]) if r["spent"] <= r["limit_idr"] else "Rp0",
         "over_by": fmt.idr(r["spent"] - r["limit_idr"]) if r["spent"] > r["limit_idr"] else None,
         "used_percent": r["spent"] * 100 // r["limit_idr"]} for r in rows]}


async def delete_transaction(jid: str, transaction_id: int):
    row = await db.pool().fetchrow("SELECT * FROM transactions WHERE id = $1 AND jid = $2", int(transaction_id), jid)
    if not row:
        raise ValueError(f"no transaction #{transaction_id}")
    kind = "income" if row["type"] == "in" else "expense"
    return await pending.request(
        jid, "delete_transaction", {"id": row["id"]},
        f"Delete {kind} #{row['id']} {fmt.idr(row['amount_idr'])} {row['category']}"
        f"{' (' + row['note'] + ')' if row['note'] else ''} on {await fmt.local(row['occurred_at'])}?")


async def _do_delete_transaction(conn, p):
    await conn.execute("DELETE FROM transactions WHERE id = $1", p["id"])
    return f"Transaction #{p['id']} deleted."


pending.register("delete_transaction", _do_delete_transaction)

RANGE = {"from": {"type": "string", "description": "ISO date/time, inclusive. Omit both for this month."},
         "to": {"type": "string", "description": "ISO date/time, exclusive"}}
AMOUNT = {"type": "integer", "description": "Whole rupiah, e.g. 25000 for 25rb / 25k"}
agent.register_tool(
    "add_transaction", "Record income (in) or an expense (out). Use the amount the owner wrote, in whole rupiah.",
    {"type": {"type": "string", "enum": ["in", "out"]}, "amount_idr": AMOUNT,
     "category": {"type": "string", "description": "short, lowercase, e.g. makan, transport, gaji"},
     "note": {"type": "string"}, "occurred_at": {"type": "string", "description": "ISO; omit for now"}},
    add_transaction, required=["type", "amount_idr", "category"], needs_jid=True)
agent.register_tool(
    "query_transactions", "List transactions, newest first.",
    {**RANGE, "category": {"type": "string"}, "type": {"type": "string", "enum": ["in", "out"]},
     "limit": {"type": "integer"}},
    lambda jid, **a: query_transactions(jid, a.pop("from", None), **a), needs_jid=True)
agent.register_tool(
    "sum_transactions", "Totals of income, expense and net. Always use this for any total; never add numbers yourself.",
    {**RANGE, "group_by": {"type": "string", "enum": ["category", "day", "none"]}, "category": {"type": "string"}},
    lambda jid, **a: sum_transactions(jid, a.pop("from", None), **a), needs_jid=True)
agent.register_tool(
    "set_budget", "Set the monthly spending limit for a category.",
    {"category": {"type": "string"}, "limit_idr": AMOUNT}, set_budget, required=["category", "limit_idr"],
    needs_jid=True)
agent.register_tool(
    "budget_status", "Spending against each budget for a month.",
    {"period": {"type": "string", "description": "YYYY-MM; omit for this month"}}, budget_status, needs_jid=True)
agent.register_tool(
    "delete_transaction", "Delete a transaction (the owner must confirm).",
    {"transaction_id": {"type": "integer"}}, delete_transaction, required=["transaction_id"], needs_jid=True)

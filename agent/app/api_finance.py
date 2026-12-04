"""Admin API for the Finance page: month summary, budgets, transactions, CSV export."""
import csv
import io

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app import auth, db, finance, fmt
from app.api_schedule import _jid, _run

router = APIRouter(prefix="/api/finance", dependencies=[Depends(auth.require_admin)])
PERIOD = Query(None, pattern=r"^\d{4}-\d{2}$")


class TransactionIn(BaseModel):
    type: str = Field(pattern="^(in|out)$")
    amount_idr: int = Field(gt=0, le=10**13)
    category: str = Field(min_length=1, max_length=50)
    note: str = Field(default="", max_length=500)
    occurred_at: str | None = Field(default=None, max_length=40)


class BudgetIn(BaseModel):
    category: str = Field(min_length=1, max_length=50)
    limit_idr: int = Field(gt=0, le=10**13)


async def _month(period: str | None):
    return await _run(finance.month_range(period))


async def _transactions(start, end, limit: int | None):
    return await db.pool().fetch(
        "SELECT id, type, amount_idr, category, note, occurred_at, source FROM transactions"
        " WHERE occurred_at >= $1 AND occurred_at < $2 ORDER BY occurred_at DESC, id DESC LIMIT $3",
        start, end, limit)


@router.get("")
async def summary(period: str | None = PERIOD):
    period, start, end = await _month(period)
    total = (await finance.totals(None, start, end) or [{"income": 0, "expense": 0, "count": 0}])[0]
    _, budgets = await finance.budgets(None, period)
    return {"period": period, "timezone": str(await fmt.tz()),
            "total": {k: total[k] for k in ("income", "expense", "count")},
            "by_category": await finance.totals(None, start, end, "category"),
            "by_day": await finance.totals(None, start, end, "day"),
            "budgets": budgets,
            "transactions": [dict(r) for r in await _transactions(start, end, 300)]}


@router.post("/transactions")
async def add(body: TransactionIn):
    return await _run(finance.add_transaction(await _jid(), body.type, body.amount_idr, body.category, body.note,
                                              body.occurred_at))


@router.delete("/transactions/{transaction_id}")
async def delete(transaction_id: int):
    if not await db.pool().fetchval("DELETE FROM transactions WHERE id = $1 RETURNING id", transaction_id):
        raise HTTPException(404, "transaction not found")
    return {"deleted": transaction_id}


@router.put("/budgets")
async def put_budget(body: BudgetIn):
    return await _run(finance.set_budget(await _jid(), body.category, body.limit_idr))


@router.delete("/budgets/{category}")
async def delete_budget(category: str):
    if not await db.pool().fetchval("DELETE FROM budgets WHERE category = $1 RETURNING 1", category.strip().lower()):
        raise HTTPException(404, "budget not found")
    return {"deleted": category}


@router.get("/export.csv")
async def export(period: str | None = PERIOD):
    period, start, end = await _month(period)
    tz = await fmt.tz()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["id", "date", "type", "amount_idr", "category", "note", "source"])
    for r in reversed(await _transactions(start, end, None)):
        writer.writerow([r["id"], r["occurred_at"].astimezone(tz).strftime("%Y-%m-%d %H:%M"), r["type"],
                         r["amount_idr"], r["category"], r["note"], r["source"]])
    return Response(out.getvalue(), media_type="text/csv",
                    headers={"content-disposition": f'attachment; filename="wagent-{period}.csv"'})

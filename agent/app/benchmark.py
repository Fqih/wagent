"""Benchmark: 30 real-style Indonesian messages against one or more models.

Scores the first tool call of each reply (right tool, valid arguments, exact amount and date)
and records latency and tokens. Nothing is executed and nothing is written to the database.

    docker compose exec agent python -m app.benchmark                     # the configured model
    docker compose exec agent python -m app.benchmark model-a model-b     # same endpoint, other models
"""
import asyncio
import json
import statistics
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from app import agent, db, llm, transport  # noqa: F401 (transport registers every tool)

NOW = datetime(2026, 12, 4, 10, 0, tzinfo=ZoneInfo("Asia/Jakarta"))  # a Friday; dates below follow from it

# (message, expected tool or None for a plain reply, expected argument values)
# A value that is a str starting with "~" only has to appear in the argument (case-insensitive);
# date/time values only have to start with the expected prefix.
CASES = [
    ("makan siang nasi padang 35rb", "add_transaction", {"type": "out", "amount_idr": 35000}),
    ("bensin 150 ribu", "add_transaction", {"type": "out", "amount_idr": 150000}),
    ("gajian masuk 8,5jt", "add_transaction", {"type": "in", "amount_idr": 8500000}),
    ("kopi 18k tadi pagi", "add_transaction", {"type": "out", "amount_idr": 18000}),
    ("bayar listrik Rp 412.500", "add_transaction", {"type": "out", "amount_idr": 412500}),
    ("dapet transferan dari klien 2.750.000", "add_transaction", {"type": "in", "amount_idr": 2750000}),
    ("grab ke kantor 27rb kemarin", "add_transaction", {"type": "out", "amount_idr": 27000, "occurred_at": "2026-12-03"}),
    ("beli buku 1,2 juta", "add_transaction", {"type": "out", "amount_idr": 1200000}),
    ("parkir 5000", "add_transaction", {"type": "out", "amount_idr": 5000}),
    ("jual sepatu bekas laku 300rb", "add_transaction", {"type": "in", "amount_idr": 300000}),
    ("total pengeluaran bulan ini berapa?", "sum_transactions", {}),
    ("pengeluaran per kategori bulan lalu", "sum_transactions", {"group_by": "category", "from": "2026-11-01"}),
    ("minggu ini habis berapa buat makan?", "sum_transactions", {"category": "~makan"}),
    ("lihat 5 transaksi terakhir", "query_transactions", {"limit": 5}),
    ("set budget makan 1,5jt sebulan", "set_budget", {"category": "~makan", "limit_idr": 1500000}),
    ("sisa budget bulan ini gimana?", "budget_status", {}),
    ("hapus transaksi nomor 12", "delete_transaction", {"transaction_id": 12}),
    ("besok jam 10 rapat sama Budi", "create_event", {"start_at": "2026-12-05T10:00", "title": "~budi"}),
    ("senin depan jam 2 siang dentist", "create_event", {"start_at": "2026-12-07T14:00"}),
    ("tanggal 20 desember nikahan Rina jam 11", "create_event", {"start_at": "2026-12-20T11:00", "title": "~rina"}),
    ("jadwal aku minggu depan apa aja?", "list_events", {"from": "2026-12-07"}),
    ("ingetin aku minum obat jam 8 malam", "create_reminder", {"due_at": "2026-12-04T20:00", "text": "~obat"}),
    ("ingatkan bayar kos tiap bulan tanggal 1 jam 9 pagi", "create_reminder", {"repeat": "monthly", "due_at": "2026-12-01T09:00|2027-01-01T09:00"}),
    ("tiap hari jam 6 pagi ingetin olahraga", "create_reminder", {"repeat": "daily", "due_at": "2026-12-05T06:00"}),
    ("30 menit lagi ingetin angkat jemuran", "create_reminder", {"due_at": "2026-12-04T10:30"}),
    ("kirimin slip gaji bulan lalu", "find_files", {"doc_period": "2026-11"}),
    ("cari file kontrak kerja", "find_files", {"query": "~kontrak"}),
    ("tandai file 7 sebagai rahasia", "set_file_meta", {"file_id": 7, "sensitive": True}),
    ("makasih ya", None, {}),
    ("kamu bisa bantu apa aja?", None, {}),
]


def check(expected: dict, args: dict) -> list[str]:
    problems = []
    for key, want in expected.items():
        got = args.get(key)
        if isinstance(want, str) and want.startswith("~"):
            ok = isinstance(got, str) and want[1:] in got.lower()
        elif isinstance(want, str) and (want[:4].isdigit()):
            ok = isinstance(got, str) and any(got.startswith(w) for w in want.split("|"))
        else:
            ok = got == want
        if not ok:
            problems.append(f"{key}={got!r} (want {want!r})")
    return problems


async def run_case(cfg: dict, system: str, specs: list[dict], text: str, tool, expected: dict) -> dict:
    body = {"model": cfg["model"], "stream": False, "messages": [{"role": "system", "content": system},
                                                {"role": "user", "content": text}], "tools": specs}
    started = time.monotonic()
    try:
        data = await llm._request(cfg, "POST", "/chat/completions", body)
        msg = data["choices"][0]["message"]
    except (llm.LLMError, KeyError, IndexError, TypeError) as err:
        return {"ok": False, "valid": False, "error": str(err)[:120], "ms": round((time.monotonic() - started) * 1000)}
    ms = round((time.monotonic() - started) * 1000)
    usage = data.get("usage") or {}
    result = {"ms": ms, "in": usage.get("prompt_tokens", 0), "out": usage.get("completion_tokens", 0)}
    calls = msg.get("tool_calls") or []
    if tool is None:
        return {**result, "ok": not calls, "error": None if not calls else f"called {calls[0]['function']['name']}"}
    if not calls:
        return {**result, "ok": False, "valid": False, "error": "no tool call"}
    name = calls[0]["function"]["name"]
    try:
        args = json.loads(calls[0]["function"].get("arguments") or "{}")
    except ValueError:
        return {**result, "ok": False, "valid": False, "error": "arguments are not JSON"}
    required = agent.TOOLS.get(name, {}).get("spec", {}).get("function", {}).get("parameters", {}).get("required", [])
    valid = name in agent.TOOLS and all(k in args for k in required)
    problems = [f"tool {name}"] if name != tool else check(expected, args)
    amount_ok = "amount_idr" not in expected or args.get("amount_idr") == expected["amount_idr"]
    return {**result, "ok": valid and not problems, "valid": valid, "amount_ok": amount_ok,
            "error": "; ".join(problems) or (None if valid else "missing required argument")}


async def bench(cfg: dict) -> dict:
    p = {**await agent.persona(), "timezone": "Asia/Jakarta"}
    system = agent.system_prompt(p, NOW)
    specs = [t["spec"] for t in agent.TOOLS.values()]
    results = []
    for text, tool, expected in CASES:
        r = await run_case(cfg, system, specs, text, tool, expected)
        results.append(r)
        print(f"  {'ok ' if r['ok'] else 'BAD'} {r['ms']:>6} ms  {text}" + (f"  <- {r['error']}" if r.get("error") else ""))
    money = [r for r, c in zip(results, CASES) if "amount_idr" in c[2]]
    return {"model": cfg["model"], "correct": sum(r["ok"] for r in results), "total": len(results),
            "valid_args": sum(r.get("valid", True) for r in results),
            "amounts": f"{sum(r.get('amount_ok', False) for r in money)}/{len(money)}",
            "median_ms": round(statistics.median(r["ms"] for r in results)),
            "tokens_in": sum(r.get("in", 0) for r in results), "tokens_out": sum(r.get("out", 0) for r in results)}


async def main(models: list[str]) -> None:
    await db.connect()
    try:
        cfg = await llm.config()
        if cfg is None:
            sys.exit("No LLM configured. Set one up under Assistant in the dashboard first.")
        summaries = []
        for model in models or [cfg["model"]]:
            print(f"\n== {model}")
            summaries.append(await bench({**cfg, "model": model}))
    finally:
        await db.close()
    print("\nmodel                              correct  valid args  amounts  median   tokens in/out")
    for s in summaries:
        print(f"{s['model'][:34]:<34} {s['correct']:>3}/{s['total']:<4} {s['valid_args']:>6}/{s['total']:<4}"
              f" {s['amounts']:>7} {s['median_ms']:>6} ms  {s['tokens_in']}/{s['tokens_out']}")
    print("Multiply tokens by your provider's price per token for the cost of these 30 messages.")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))

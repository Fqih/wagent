"""Parsing and formatting shared by tools: owner-local datetimes and rupiah amounts."""
from datetime import datetime
from zoneinfo import ZoneInfo

from app import agent


async def tz() -> ZoneInfo:
    return ZoneInfo((await agent.persona())["timezone"])


async def parse_when(value: str) -> datetime:
    """ISO 8601 from the model; without an offset it means the owner's local time."""
    try:
        when = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as err:
        raise ValueError(f"not an ISO 8601 date/time: {value!r}") from err
    return when if when.tzinfo else when.replace(tzinfo=await tz())


async def local(when: datetime) -> str:
    return when.astimezone(await tz()).strftime("%a %d %b %Y %H:%M")


def idr(amount: int) -> str:
    """25000 -> 'Rp25.000' (Indonesian thousands separator)."""
    return f"Rp{amount:,}".replace(",", ".")

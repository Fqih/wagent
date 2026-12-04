#!/usr/bin/env python3
"""Send a fake WhatsApp message to the agent, exactly as the gateway would. No WhatsApp involved.

Examples:
  scripts/mock_wa.py "catat makan siang 35rb"
  scripts/mock_wa.py ya --quote FAKE3          # reply to a bot message
  scripts/mock_wa.py halo --id SAME --twice    # duplicate delivery: stored once
"""
import argparse
import json
import os
import time
import urllib.request
import uuid
from pathlib import Path


def env_token() -> str:
    if os.environ.get("GATEWAY_TOKEN"):
        return os.environ["GATEWAY_TOKEN"]
    env = Path(__file__).resolve().parent.parent / ".env"
    for line in env.read_text().splitlines() if env.exists() else []:
        if line.startswith("GATEWAY_TOKEN="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("GATEWAY_TOKEN not set and not found in .env")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("text")
    parser.add_argument("--agent", default=os.environ.get("AGENT_URL", "http://127.0.0.1:48723"))
    parser.add_argument("--jid", default="6281200000001@s.whatsapp.net")
    parser.add_argument("--id", default=None, help="WhatsApp message id (default: random)")
    parser.add_argument("--quote", default=None, help="id of the bot message being replied to")
    parser.add_argument("--twice", action="store_true", help="deliver the same message twice")
    args = parser.parse_args()
    body = {"wa_msg_id": args.id or f"MOCK{uuid.uuid4().hex[:12].upper()}", "jid": args.jid, "text": args.text,
            "quoted_id": args.quote, "ts": int(time.time())}
    for _ in range(2 if args.twice else 1):
        req = urllib.request.Request(f"{args.agent}/internal/webhook", data=json.dumps(body).encode(), method="POST",
                                     headers={"content-type": "application/json", "x-gateway-token": env_token()})
        with urllib.request.urlopen(req, timeout=30) as res:
            print(body["wa_msg_id"], res.read().decode())


if __name__ == "__main__":
    main()

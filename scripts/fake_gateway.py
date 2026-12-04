#!/usr/bin/env python3
"""Stand-in for the WhatsApp gateway during development: prints what the agent sends, never touches WhatsApp.

Run: python3 scripts/fake_gateway.py [--port 3000], then start the agent with GATEWAY_URL=http://localhost:3000.
"""
import argparse
import itertools
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ids = itertools.count(1)


class Handler(BaseHTTPRequestHandler):
    def _reply(self, body, code=200):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._reply({"state": "open", "me": "fake@s.whatsapp.net"} if self.path in ("/status", "/health") else {}, 200)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
        if self.path == "/send":
            msg_id = f"FAKE{next(ids)}"
            print(f"--> {body.get('jid')} [{msg_id}] quoted={body.get('quoted_id')}\n{body.get('text') or ''}"
                  + (f"\n[file {body['file_path']}]" if body.get("file_path") else ""), flush=True)
            return self._reply({"id": msg_id})
        if self.path == "/pair":
            return self._reply({"code": "FAKE-CODE"})
        self._reply({})

    def log_message(self, *_):
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=3000)
    port = parser.parse_args().port
    print(f"fake gateway on :{port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()

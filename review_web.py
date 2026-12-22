"""Local browser interface for reviewing ticket actions."""

import argparse
from datetime import datetime, timezone
from hmac import compare_digest
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from secrets import token_hex
from urllib.parse import parse_qs

from ticket_store import ApprovalError, TicketStore


def history_html(records):
    if not records:
        return "<p>No previous reviews.</p>"
    rows = []
    for item in records:
        executed = item["executed_at"]
        stamp = (datetime.fromtimestamp(executed, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
                 if executed is not None else "—")
        cells = [item["ticket_id"], item["caller"], item["previous_revision"],
                 item["previous_status"] + " → " + item["proposed_status"],
                 item["result"], stamp]
        rows.append("<tr>" + "".join(f"<td>{escape(str(x))}</td>" for x in cells) + "</tr>")
    return ('<div style="overflow:auto"><table><thead><tr><th>Ticket</th><th>Caller</th>'
            '<th>Revision</th><th>Change</th><th>Result</th><th>Local execution</th>'
            '</tr></thead><tbody>' + "".join(rows) + '</tbody></table></div>')


def make_handler(store, origin, token):
    class ReviewHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.headers.get("Host") != origin.removeprefix("http://") or self.path != "/":
                self.send_error(404)
                return
            cards = []
            for record in store.pending_approvals():
                ticket = escape(record["ticket_id"])
                current = escape(record["previous_status"])
                proposed = escape(record["proposed_status"])
                request_id = escape(record["id"], quote=True)
                cards.append(f"""
                <article>
                  <h2>{ticket}</h2>
                  <p>{current} → <strong>{proposed}</strong></p>
                  <p>Requested by {escape(record["caller"])} · Ticket revision {record["previous_revision"]}</p>
                  <form method="post" action="/review">
                    <input type="hidden" name="id" value="{request_id}">
                    <input type="hidden" name="token" value="{token}">
                    <button name="decision" value="approve">Approve</button>
                    <button name="decision" value="reject">Reject</button>
                  </form>
                </article>""")
            content = "".join(cards) or "<p>No pending ticket changes.</p>"
            body = f"""<!doctype html><html lang="en"><meta charset="utf-8">
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <title>Ticket approvals</title>
            <style>
              body {{ font: 1rem/1.5 system-ui; max-width: 68rem; margin: 3rem auto; padding: 0 1rem }}
              table {{ border-collapse: collapse; width: 100% }}
              td, th {{ text-align: left; padding: .6rem; border-bottom: 1px solid #8995a4 }}
              td {{ overflow-wrap: anywhere; min-width: 6rem }}
              article {{ border-top: 1px solid; padding: 1rem 0 }}
              button {{ font: inherit; padding: .4rem .8rem; margin-right: .5rem }}
              @media (prefers-color-scheme: dark) {{ body {{ color-scheme: dark; background: #171717; color: #f3f3f3 }} }}
            </style>
            <main><h1>Ticket approvals</h1>{content}
            <h2>Approval history</h2>
            <p>Up to 25 requests, newest proposals first. Approved requests still need to be applied.
            Forwarded changes were handled by the upstream ticket service.</p>
            {history_html(store.recent_reviews())}</main></html>""".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if (self.path != "/review" or self.headers.get("Origin") != origin
                    or self.headers.get("Host") != origin.removeprefix("http://")):
                self.send_error(403)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 4096:
                    raise ValueError
                form = parse_qs(self.rfile.read(length).decode("utf-8"), max_num_fields=3)
            except ValueError:
                self.send_error(400)
                return
            decision = form.get("decision", [""])[0]
            submitted_token = form.get("token", [""])[0]
            if not compare_digest(submitted_token.encode(), token.encode()) or decision not in {"approve", "reject"}:
                self.send_error(403)
                return
            try:
                store.review(form.get("id", [""])[0], approved=decision == "approve")
            except ApprovalError:
                self.send_error(409, "This request is no longer pending.")
                return
            self.send_response(303)
            self.send_header("Location", "/")
            self.end_headers()

    return ReviewHandler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, default=Path(__file__).with_name("demo.sqlite3"))
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535.")
    origin = f"http://127.0.0.1:{args.port}"
    handler = make_handler(TicketStore(args.database), origin, token_hex(32))
    with HTTPServer(("127.0.0.1", args.port), handler) as server:
        print(f"Open {origin} to review ticket actions.", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()

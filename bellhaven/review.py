"""Local, explicit-review UI for Bellhaven's proposal store."""
import argparse
from collections import Counter
from html import escape as html_escape
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import re
import secrets
from urllib.parse import parse_qs, urlsplit

from .core import CRM, Store, WRITE_OPS, apply_proposal, review_snapshot

_CSS = """
:root{color-scheme:light;--ink:#132839;--muted:#486070;--border:#c5d2d9;--bg:#f3f7f9}
*{box-sizing:border-box}body{font:16px/1.5 system-ui,sans-serif;margin:0;background:var(--bg);color:var(--ink)}
header{background:#11384a;color:white;padding:2rem max(1rem,calc((100vw - 75rem)/2))}
main{max-width:77rem;margin:auto;padding:1rem}h1,h2,h3,p{margin:.35em 0}.muted{color:var(--muted)}
.card,.toolbar,.notice{padding:1.15rem;margin:0 0 1rem;background:white;border:1px solid var(--border);border-radius:.7rem}
.grid,.actions{display:grid;grid-template-columns:1fr 1fr;gap:1rem}.grid>section{min-width:0;background:var(--bg);padding:.75rem;border-radius:.5rem}
.badge{display:inline-block;border-radius:1rem;background:#e5f1f3;padding:.16rem .7rem;margin:.2rem .25rem .2rem 0}
label{display:inline-block;margin:.35rem .55rem .35rem 0}button,select,input{font:inherit;padding:.42rem .65rem;border:1px solid #66818e;border-radius:.35rem;color:inherit;background:white}
button{cursor:pointer}.approve{background:#155b4e;color:white}.reject{border-color:#98383c;color:#8a2529}
a{color:#125675} :focus-visible{outline:3px solid #bb6500;outline-offset:2px}
pre,code{white-space:pre-wrap;overflow-wrap:anywhere}pre{margin:.35em 0}dt{font-weight:650}
@media(max-width:700px){.grid,.actions{grid-template-columns:1fr}}
"""
_EMAIL = re.compile(r"(?i)\b[\w.!#$%&'*+/=?^_`{|}~-]+@[\w.-]+\.[a-z]{2,}\b")
_PHONE = re.compile(r"(?<![\w.])(?:\+?1[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4}(?![\w.])")
_PII_KEY = re.compile(r"(?i)(?:^|[^a-z])(e_?mail|phone|mobile|first_?name|last_?name|full_?name|contact_?name|contact|person|street|address|linkedin|social|author)(?:$|[^a-z])")


def _text(value):
    return _PHONE.sub("[phone omitted]", _EMAIL.sub("[email omitted]", str(value)))


def _e(value):
    return html_escape(_text(value), quote=True)


def _safe(value):
    if isinstance(value, dict):
        facility_fields = {"street", "billing_street"}
        return {_text(k): "[omitted]" if k not in facility_fields and _PII_KEY.search(str(k)) else _safe(v)
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe(v) for v in value]
    if isinstance(value, str):
        return _text(value)
    return value


def _dump(value):
    return html_escape(json.dumps(_safe(value), indent=2, ensure_ascii=False, default=str), quote=True)


def _evidence(value):
    rows = value if isinstance(value, (tuple, list)) else [value]
    rendered = []
    for row in rows:
        if isinstance(row, dict):
            website = row.get("website") or {}
            url = (row.get("url") or row.get("link") or row.get("source_url")
                   or (website.get("source_url") if isinstance(website, dict) else None))
        else:
            url = row
        link = ""
        if isinstance(url, str):
            try:
                parts = urlsplit(url)
                if (parts.scheme == "https" and parts.hostname and not parts.username
                        and not parts.password and "@" not in url
                        and not any(ord(c) < 32 for c in url)):
                    link = ('<a href="' + html_escape(url, quote=True)
                            + '" target="_blank" rel="noopener noreferrer">Open external evidence</a>')
            except ValueError:
                pass
        detail = ({k: v for k, v in row.items() if k not in {"url", "link", "source_url"}}
                  if isinstance(row, dict) and link else row)
        rendered.append(f"<li>{link}<pre>{_dump(detail)}</pre></li>")
    return "<ul>" + "".join(rendered) + "</ul>"


def render(proposals, token, state="", classification="", notice=""):
    selected = [p for p in proposals
                if (not state or p.get("state") == state)
                and (not classification or p.get("classification") == classification)]
    def select(key, current):
        values = sorted({str(p[key]) for p in proposals if p.get(key)})
        options = ['<option value="">All</option>']
        for value in values:
            mark = " selected" if value == current else ""
            options.append(f'<option value="{_e(value)}"{mark}>{_e(value)}</option>')
        return f'<label>{_e(key.title())} <select name="{key}">{"".join(options)}</select></label>'
    cards = []
    for p in selected:
        pid = str(p["id"])
        stable = html_escape(pid, quote=True)
        pstate = str(p.get("state", "unknown"))
        op = p.get("operation", p.get("action"))
        approval = rejection = ""
        if op in WRITE_OPS and pstate == "pending":
            approval = '<button class="approve" name="action" value="approve">Approve &amp; apply</button>'
        elif op in WRITE_OPS and pstate in {"applying", "needs_review"}:
            approval = '<button class="approve" name="action" value="approve">Resume verification / apply</button>'
        if pstate == "pending" and (op in WRITE_OPS or op == "review_only"):
            rejection = '<button class="reject" name="action" value="reject">Reject</button>'
        actions = ""
        if approval or rejection:
            actions = f'''<form method="post" action="/review">
<input type="hidden" name="csrf" value="{html_escape(token, quote=True)}">
<input type="hidden" name="id" value="{stable}">
<input type="hidden" name="expected_snapshot" value="{review_snapshot(p)}">
<div class="actions"><label>Reviewer <input required name="reviewer" maxlength="80" autocomplete="off"></label>
<label>Review note <input name="note" maxlength="500" autocomplete="off"></label></div>
{approval} {rejection}</form>'''
        audit_keys = {"reviewer", "note", "changed_at", "journal", "error", "review_note", "audit", "audit_fields", "audit_log",
                      "applied_at", "updated_at", "rejected_at", "created_at", "verified_at",
                      "decided_at", "decision_at", "postcondition", "result"}
        audit = {k: p[k] for k in sorted(audit_keys & p.keys()) if p[k] is not None}
        verified_link = (f'<p><a href="/verified?id={stable}">Open live CRM record</a></p>'
                         if pstate == "applied" and op in WRITE_OPS else "")
        cards.append(f'''<article class="card" id="proposal-{stable}">
<div><span class="badge">{_e(pstate)}</span><span class="badge">{_e(p.get("classification", ""))}</span></div>
<h2>{_e(p.get("subject", "Untitled proposal"))}</h2>
<p class="muted">Proposal <code>{stable}</code> · Account <code>{_e(p.get("account_id", "—"))}</code></p>
<p>{_e(p.get("reason", ""))}</p>
<div class="grid"><section><h3>Evidence</h3>{_evidence(p.get("evidence", []))}</section>
<section><h3>Proposed operation</h3><pre>{_dump(p.get("operation"))}</pre><h3>Changes</h3>
<pre>{_dump(p.get("changes", {}))}</pre><h3>Guard</h3><pre>{_dump(p.get("guard", {}))}</pre></section></div>
<h3>Audit</h3><pre>{_dump(audit) if audit else "No recorded decision yet."}</pre>{verified_link}{actions}</article>''')
    counts = " ".join(f'<span class="badge">{_e(k)}: {v}</span>' for k, v in
                      sorted(Counter(str(p.get("state", "unknown")) for p in proposals).items()))
    banner = f'<aside class="notice" role="status">{_e(notice)}</aside>' if notice else ""
    return f'''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Bellhaven | Review queue</title>
<style>{_CSS}</style><header><p>Bellhaven</p><h1>Proposal review</h1>
<p>Review the evidence before changing the CRM. Only “Approve &amp; apply” can apply a proposal.</p></header>
<main>{banner}<div class="toolbar"><p>{len(selected)} of {len(proposals)} proposals</p><div>{counts}</div>
<form method="get" action="/">{select("state", state)}{select("classification", classification)}
<button type="submit">Filter / refresh</button> <a href="/">Clear filters</a></form></div>
{"".join(cards) or '<p class="card">No proposals match these filters.</p>'}</main></html>'''


class ReviewServer(HTTPServer):
    def __init__(self, db_path, port):
        # Initialize the local queue exactly once, before accepting requests.
        # Rendering and refreshing call only the read method on this instance.
        self.store = Store(db_path)
        self.csrf = secrets.token_urlsafe(32)
        self.notice = ""
        super().__init__(("127.0.0.1", port), ReviewHandler)


class ReviewHandler(BaseHTTPRequestHandler):
    def _host_allowed(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def _respond(self, status, body):
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
        # Keep a genuine Origin for same-origin form POSTs. no-referrer can
        # make Chromium send Origin:null; cross-origin referrers stay absent.
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if not self._host_allowed():
            return self._respond(403, "Use the loopback URL printed by the server.")
        request = urlsplit(self.path)
        if request.path == "/verified":
            return self._verified(request.query)
        if request.path != "/":
            return self._respond(404, "Not found.")
        try:
            query = parse_qs(request.query, max_num_fields=8)
            proposals = list(self.server.store.list())
            body = render(proposals, self.server.csrf, query.get("state", [""])[0],
                          query.get("classification", [""])[0], self.server.notice)
        except Exception:
            return self._respond(500, "Could not read the review queue. Check the local database configuration.")
        self._respond(200, body)

    def _verified(self, query_string):
        """Browser readback against the authenticated live API, not cached evidence."""
        try:
            query = parse_qs(query_string, max_num_fields=2)
            key, = query.get("id", [])
            if not re.fullmatch(r"[0-9a-f]{64}", key):
                return self._respond(400, "Invalid proposal.")
            p = self.server.store.get(key)
            if p["state"] != "applied":
                return self._respond(404, "This proposal has no verified write.")
            crm = CRM.from_env()
            ids = list(dict.fromkeys(i for i in (p.get("account_id"), p.get("journal", {}).get("new_id")) if i))
            keep = ("account_id", "name", "parent_id", "parent_name", "billing_street",
                    "billing_city", "billing_state", "billing_zip", "care_type", "status",
                    "chow_current_account", "duplicate_of_account")
            panels = []
            for account_id in ids:
                row = crm.get_account(account_id)
                excerpt = {k:row.get(k) for k in keep}
                panels.append(f'<article class="card"><h2>{_e(row.get("name"))}</h2>'
                              f'<p>Verified live GET <code>{_e(crm.base_url + crm._account_path(account_id))}</code></p>'
                              f'<pre>{_dump(excerpt)}</pre></article>')
        except Exception:
            return self._respond(502, "Live account readback could not be verified.")
        return self._respond(200, f'''<!doctype html><html lang="en"><meta charset="utf-8">
<title>Bellhaven | Live CRM verification</title><style>{_CSS}</style>
<header><p>Bellhaven</p><h1>Live CRM verification</h1><p>The authenticated CRM returned these fields now.</p></header>
<main><p><a href="/#proposal-{_e(key)}">Back to proposal</a></p>{''.join(panels)}</main></html>''')

    def do_POST(self):
        if not self._host_allowed():
            return self._respond(403, "Invalid host.")
        if self.path != "/review":
            return self._respond(404, "Not found.")
        origin = self.headers.get("Origin")
        if origin and origin != f"http://127.0.0.1:{self.server.server_port}":
            return self._respond(403, "Invalid request origin.")
        if self.headers.get_content_type() != "application/x-www-form-urlencoded":
            return self._respond(415, "Unsupported form.")
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 8192:
                raise ValueError("invalid body size")
            fields = parse_qs(self.rfile.read(length).decode("utf-8"),
                              keep_blank_values=True, max_num_fields=6)
            if set(fields) != {"csrf", "id", "reviewer", "note", "action", "expected_snapshot"} or any(len(v) != 1 for v in fields.values()):
                raise ValueError("invalid fields")
            csrf, pid, reviewer, note, action, snapshot = (fields[k][0].strip() for k in
                                                ("csrf", "id", "reviewer", "note", "action", "expected_snapshot"))
        except (ValueError, UnicodeError):
            return self._respond(400, "Invalid review form.")
        if not secrets.compare_digest(csrf.encode(), self.server.csrf.encode()):
            return self._respond(403, "Invalid review token. Reload the review queue.")
        if (not pid or len(pid) > 200 or not reviewer or len(reviewer) > 80 or len(note) > 500
                or action not in {"approve", "reject"} or not re.fullmatch(r"[0-9a-f]{64}", snapshot)):
            return self._respond(400, "Invalid review fields.")
        try:
            store = self.server.store
            if action == "reject":
                store.reject(pid, reviewer, note, expected_snapshot=snapshot)
                self.server.notice = "Rejected; no CRM change was made."
            else:
                result = apply_proposal(store, CRM.from_env(), pid, reviewer, note, expected_snapshot=snapshot)
                status = result.get("status") or result.get("state") if isinstance(result, dict) else result
                self.server.notice = f"Apply returned: {status}." if status else "Apply completed. See the proposal audit."
        except Exception:
            self.server.notice = "Review not confirmed. Check the proposal audit before retrying."
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=os.environ.get("BELLHAVEN_DB", "state/review.sqlite3"), help="local proposal store")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with ReviewServer(args.db, args.port) as server:
        print(f"Bellhaven review: http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

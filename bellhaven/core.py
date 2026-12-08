"""Durable, one-at-a-time approval and CRM writes for Bellhaven."""
import contextlib
import datetime as dt
import decimal
import hashlib
import json
import os
import pathlib
import re
import sqlite3
import time
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

if os.name == "nt":
    import msvcrt
else:
    import fcntl

ORIGIN = "https://analyst-assessment-production.up.railway.app"
PATH = "/api/v1/accounts"
WRITE_OPS = {"update", "duplicate", "create", "chow"}
IDENTITY = ("name", "billing_street", "billing_zip", "parent_id")
FIELDS = {"name", "parent_id", "billing_street", "billing_city", "billing_state",
          "billing_zip", "care_type", "status", "note", "duplicate_of_account"}
CHOW_FIELD = "chow_current_account"

class Conflict(ValueError):
    """Proposal or current CRM state cannot safely authorize a write."""

class CRMError(RuntimeError):
    """The CRM request did not complete normally."""

class UncertainWrite(CRMError):
    """A write could have happened; verify before any further action."""

def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)

def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")

def _fingerprint(p):
    canonical = {k: p.get(k) for k in ("classification", "account_id", "subject", "changes")}
    canonical["operation"] = p.get("operation", p.get("action"))
    return hashlib.sha256(_json(canonical).encode()).hexdigest()

def review_snapshot(p):
    """Bind the reviewer to the exact data and state shown on their card."""
    data = {k: p.get(k) for k in ("id", "classification", "subject", "operation", "action",
             "account_id", "reason", "guard", "changes", "evidence", "state", "journal")}
    return hashlib.sha256(_json(data).encode()).hexdigest()

def _check_snapshot(p, expected):
    if expected is not None and review_snapshot(p) != expected:
        raise Conflict("Proposal changed after the review page loaded; refresh and review again")

class Store:
    def __init__(self, db_path):
        if str(db_path) == ":memory:":
            raise ValueError("A durable file is required")
        self.path = pathlib.Path(db_path).resolve()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not self.path.exists():
            self.path.touch(mode=0o600, exist_ok=True)
        with self.lock(), self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS proposals (
                    id TEXT PRIMARY KEY, payload TEXT NOT NULL, state TEXT NOT NULL,
                    reviewer TEXT, note TEXT, changed_at TEXT NOT NULL,
                    write_journal TEXT NOT NULL DEFAULT '{}', error TEXT
                );
            """)

    @contextlib.contextmanager
    def lock(self):
        # Unlike a SQLite transaction spanning network calls, the lock permits each
        # write intent to be durably committed before the external side effect.
        with open(str(self.path) + ".apply.lock", "a+b") as f:
            if os.name == "nt":
                if f.tell() == 0:
                    f.write(b"\0")
                    f.flush()
                f.seek(0)
                deadline = time.monotonic() + 60
                while True:
                    try:
                        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise
                        time.sleep(0.1)
                try:
                    yield
                finally:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(f, fcntl.LOCK_UN)

    @contextlib.contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _view(row):
        p = json.loads(row["payload"])
        p.update({k: row[k] for k in ("id", "state", "reviewer", "note", "changed_at", "error")})
        p["journal"] = json.loads(row["write_journal"])
        return p

    def list(self):
        with self._db() as db:
            rows = db.execute("SELECT * FROM proposals ORDER BY changed_at DESC, id").fetchall()
            return [self._view(r) for r in rows]

    def get(self, id):
        with self._db() as db:
            row = db.execute("SELECT * FROM proposals WHERE id=?", (id,)).fetchone()
        if row is None:
            raise Conflict("Unknown proposal")
        return self._view(row)

    def upsert(self, proposals):
        items = {}
        for p in proposals:
            if not isinstance(p, dict) or not p.get("operation", p.get("action")):
                raise ValueError("Proposal must define an operation")
            op = p.get("operation", p.get("action"))
            items[_fingerprint(p)] = (_json(p), "informational" if op == "noop" else "pending")
        with self.lock(), self._db() as db:
            stamp = _now()
            current = db.execute("SELECT id FROM proposals WHERE state='pending'").fetchall()
            db.executemany("UPDATE proposals SET state='stale',changed_at=? WHERE id=?",
                           [(stamp, r["id"]) for r in current if r["id"] not in items])
            for id, (body, state) in items.items():
                db.execute("""INSERT INTO proposals(id,payload,state,changed_at) VALUES (?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,state=excluded.state,
                    changed_at=CASE WHEN proposals.state=excluded.state
                                    THEN proposals.changed_at ELSE excluded.changed_at END
                    WHERE proposals.state IN ('pending','informational')
                       OR (proposals.state='stale' AND proposals.reviewer IS NULL)""",
                           (id, body, state, stamp))
        return self.list()

    def _save(self, p, state, error=None):
        with self._db() as db:
            db.execute("""UPDATE proposals SET state=?, reviewer=?, note=?, changed_at=?,
                       write_journal=?, error=? WHERE id=?""",
                       (state, p["reviewer"], p["note"], _now(), _json(p["journal"]), error, p["id"]))
        p["state"], p["error"] = state, error

    def reject(self, id, reviewer, note=None, expected_snapshot=None):
        if not reviewer or not str(reviewer).strip():
            raise Conflict("Reviewer required")
        with self.lock():
            p = self.get(id)
            _check_snapshot(p, expected_snapshot)
            if p["state"] != "pending":
                raise Conflict("Only a pending proposal can be rejected")
            p["reviewer"], p["note"] = str(reviewer).strip(), note
            self._save(p, "rejected")
            return self.get(id)

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

class CRM:
    def __init__(self, token, base_url=ORIGIN, opener=None):
        if not token or not token.strip():
            raise ValueError("BELLHAVEN_TOKEN is required")
        if base_url.rstrip("/") != ORIGIN:
            raise ValueError("Only the official Bellhaven sandbox origin is permitted")
        self.base_url = ORIGIN
        self._token = token
        self._opener = opener or urllib.request.build_opener(_NoRedirect())

    @classmethod
    def from_env(cls):
        return cls(os.environ.get("BELLHAVEN_TOKEN", ""),
                   os.environ.get("BELLHAVEN_BASE_URL", ORIGIN))

    def _request(self, method, path, payload=None):
        data = None if payload is None else _json(payload).encode()
        req = urllib.request.Request(self.base_url + path, data=data, method=method,
                                     headers={"Authorization": "Bearer " + self._token,
                                              "Accept": "application/json",
                                              "Content-Type": "application/json"})
        try:
            with self._opener.open(req, timeout=20) as response:
                raw = response.read()
            return json.loads(raw) if raw else {}
        except (OSError, ValueError, urllib.error.URLError) as exc:
            if method != "GET":
                raise UncertainWrite(f"{method} result not verified") from exc
            raise CRMError("Cannot read verified CRM data") from exc

    @staticmethod
    def _item(result):
        value = result.get("data", result) if isinstance(result, dict) else None
        if not isinstance(value, dict):
            raise CRMError("Invalid response from CRM")
        return value

    @staticmethod
    def _account_path(account_id):
        if account_id is None or str(account_id).strip() in ("", ".", ".."):
            raise ValueError("CRM account identifier required")
        return PATH + "/" + urllib.parse.quote(str(account_id), safe="")

    def list_accounts(self):
        page, accumulated, seen = 1, [], set()
        while True:
            result = self._request("GET", PATH + "?" + urllib.parse.urlencode({"page": page, "page_size": 200}))
            if not isinstance(result, dict) or not isinstance(result.get("data"), list):
                raise CRMError("Invalid account list")
            rows = result["data"]
            try:
                total = int(result["total"])
                returned_page = int(result["page"])
            except (KeyError, TypeError, ValueError) as exc:
                raise CRMError("Invalid pagination metadata") from exc
            if returned_page != page or total < 0:
                raise CRMError("Invalid pagination progress")
            for row in rows:
                account_id = row.get("account_id") if isinstance(row, dict) else None
                if account_id is None or account_id in seen:
                    raise CRMError("Missing or repeated account in pagination")
                seen.add(account_id)
                accumulated.append(row)
            if len(accumulated) == total:
                return accumulated
            if not rows or len(accumulated) > total:
                raise CRMError("Inconsistent account pagination")
            page += 1

    def get_account(self, account_id):
        item = self._item(self._request("GET", self._account_path(account_id)))
        if str(item.get("account_id")) != str(account_id):
            raise CRMError("Wrong account returned")
        return item

    def create_account(self, fields):
        return self._item(self._request("POST", PATH, fields))

    def patch_account(self, account_id, fields):
        return self._item(self._request("PATCH", self._account_path(account_id), fields))

def _val(value):
    if isinstance(value, str):
        return " ".join(value.casefold().split())
    return value

def _identity(record, fields):
    def normalize(key, value):
        if key == "parent_id":
            return str(value) if value is not None else None
        if key == "billing_zip":
            match = re.fullmatch(r"\s*(\d{5})(?:[- ]?\d{4})?\s*", str(value or ""))
            return match[1] if match else str(value or "").strip()
        words = unicodedata.normalize("NFKD", str(value or "").casefold())
        words = "".join(x for x in words if not unicodedata.combining(x))
        words = re.findall(r"[a-z0-9]+", words)
        if key == "billing_street":
            aliases = {"street":"st", "road":"rd", "avenue":"ave", "boulevard":"blvd",
                       "drive":"dr", "lane":"ln", "court":"ct", "highway":"hwy",
                       "parkway":"pkwy", "north":"n", "south":"s", "east":"e", "west":"w"}
            return " ".join(aliases.get(x, x) for x in words)
        return re.sub(r"^(?:the )?bellhaven(?: (?:at|of))?\s+", "", " ".join(words))
    return all(normalize(k, record.get(k)) == normalize(k, fields.get(k)) for k in IDENTITY)

def _exact(record, fields):
    return all(k in record and record[k] == value for k, value in fields.items())

def _finance(record):
    vals = []
    for k in ("lifetime_revenue", "outstanding_ar"):
        try:
            value = decimal.Decimal(str(record[k]))
        except (KeyError, ValueError, decimal.InvalidOperation) as exc:
            raise Conflict(f"Missing or invalid current finance field: {k}") from exc
        if not value.is_finite():
            raise Conflict(f"Invalid current finance field: {k}")
        vals.append(value)
    return tuple(vals)

def _validate(crm, p, op, changes):
    account_id = p.get("account_id")
    if not isinstance(changes, dict) or not changes or set(changes) - FIELDS:
        raise Conflict("Changes include unsupported or missing fields")
    if "duplicate_of_account" in changes and op != "duplicate":
        raise Conflict("Only a duplicate decision may add a duplicate pointer")
    if op in ("create", "chow"):
        if any(not isinstance(changes.get(k), str) or not changes[k].strip()
               for k in ("name", "billing_street", "billing_zip")):
            raise Conflict("Create must include a complete name, street, and ZIP")
        if "parent_id" not in changes:
            raise Conflict("Create must state the approved parent explicitly")
        if not changes["parent_id"] or changes.get("status") != "Active":
            raise Conflict("New current account requires an explicit parent and Active status")
    if op == "create":
        if account_id:
            raise Conflict("A new account cannot overwrite an existing account")
        return None
    if not account_id:
        raise Conflict("Existing account identifier missing")
    guard = p.get("guard")
    if not isinstance(guard, dict) or not guard:
        raise Conflict("Missing before-state guard")
    current = crm.get_account(account_id)
    if op == "chow":
        if p["journal"].get("patch") and p["journal"].get("new_id"):
            guard = {k: v for k, v in guard.items() if k != CHOW_FIELD}
        if not _exact(current, guard):
            raise Conflict("CRM account changed after review; scan again")
        if not all(n > 0 for n in _finance(current)):
            raise Conflict("CHOW requires positive lifetime revenue and open AR")
        if changes.get("parent_id") == account_id:
            raise Conflict("A CHOW account cannot parent itself to its predecessor")
        prior = current.get(CHOW_FIELD)
        if prior not in (None, "") and str(prior) != str(p["journal"].get("new_id")):
            raise Conflict("Existing CHOW pointer will not be overwritten")
    else:
        if set(changes) - set(guard):
            raise Conflict("Every patched field requires a reviewed before-value")
        missing = {k: v for k, v in guard.items() if k not in changes
                   and not (k == 'parent_name' and 'parent_id' in changes)}
        expected = p["journal"].get("patch") and _exact(current, changes)
        if not _exact(current, guard) and not (expected and _exact(current, missing)):
            raise Conflict("CRM account changed after review; scan again")
        if "parent_id" in changes:
            lifetime, ar = _finance(current)
            if lifetime < 0 or ar < 0 or (lifetime > 0 and ar > 0):
                raise Conflict("Existing or invalid balances forbid reparenting; review the financial history")
        if op == "duplicate":
            if set(changes) != {"status", "duplicate_of_account"} or changes["status"] != "Inactive":
                raise Conflict("Duplicate action may only mark inactive and link to the current account")
            if any(n != 0 for n in _finance(current)):
                raise Conflict("A duplicate must have zero lifetime revenue and zero open AR")
            target_id = changes["duplicate_of_account"]
            if not target_id or str(target_id) == str(account_id):
                raise Conflict("Invalid duplicate target")
            target = crm.get_account(target_id)
            if (not _identity(target, current) or _val(target.get("status")) != "active"
                    or target.get("duplicate_of_account") or target.get(CHOW_FIELD)):
                raise Conflict("Duplicate target is not a verified matching current account")
    return current

def _header_fields(fields, pid):
    result = dict(fields)
    marker = f"[Bellhaven review {pid}]"
    original = result.get("note")
    if original is not None and not isinstance(original, str):
        raise Conflict("Note must be a string or null")
    result["note"] = (original + "\n" if original else "") + marker
    return result, marker

def _create(store, crm, p, op, changes):
    journal = p["journal"]
    fields, marker = _header_fields(changes, p["id"])
    if journal.get("new_id"):
        account = crm.get_account(journal["new_id"])
        if not _exact(account, fields):
            raise Conflict("Previously created record no longer matches approval")
        return account["account_id"]

    matching = [a for a in crm.list_accounts() if str(a.get("account_id")) != str(p.get("account_id")) and _identity(a, fields)]
    if journal.get("post"):
        hits = [a for a in matching if marker in (a.get("note") or "")]
        if len(hits) != 1 or len(matching) != 1:
            raise UncertainWrite("Prior POST ambiguous; no additional create was attempted")
        candidate = hits[0].get("account_id")
    else:
        if matching:
            raise Conflict("Matching account already exists; rescan before creating")
        # Persist before the single POST. Even a crash before the HTTP request
        # leaves an ambiguous journal and intentionally prevents a second POST.
        journal["post"] = "intent"
        store._save(p, "applying")
        try:
            candidate = crm.create_account(fields).get("account_id")
        except (CRMError, OSError):
            candidate = None
        if candidate is None:
            matching = [a for a in crm.list_accounts() if str(a.get("account_id")) != str(p.get("account_id")) and _identity(a, fields)]
            hits = [a for a in matching if marker in (a.get("note") or "")]
            if len(hits) != 1 or len(matching) != 1:
                raise UncertainWrite("Cannot prove create outcome; refusing to recreate")
            candidate = hits[0].get("account_id")
    if candidate is None:
        raise UncertainWrite("Created account identifier not verified")
    actual = crm.get_account(candidate)
    if not _exact(actual, fields):
        raise UncertainWrite("Create readback disagreed with approved fields")
    journal["new_id"] = actual["account_id"]
    store._save(p, "applying")
    return journal["new_id"]

def _patch(store, crm, p, account_id, current, fields):
    if not _exact(current, fields):
        p["journal"]["patch"] = "intent"
        store._save(p, "applying")
        try:
            crm.patch_account(account_id, fields)
        except (CRMError, OSError):
            pass
    actual = crm.get_account(account_id)
    if not _exact(actual, fields):
        raise UncertainWrite("Patch readback disagreed with approved fields")
    # parent_name is a read-only projection of the parent_id relationship.
    # A normal reparent is allowed to change that display name, not the old
    # account's other guarded values. A CHOW pointer does not alter parent_id.
    preserved = {key: current[key] for key in p.get("guard", {})
                 if key in current and key not in fields
                 and not (key == 'parent_name' and 'parent_id' in fields)}
    if not _exact(actual, preserved):
        raise UncertainWrite("A guarded field outside the approved patch changed; do not retry automatically")
    p["journal"]["patch"] = "verified"
    return actual

def apply_proposal(store, crm, id, reviewer, note=None, expected_snapshot=None):
    """Approve and apply only this ID. A retry never repeats an uncertain POST."""
    if not reviewer or not str(reviewer).strip():
        raise Conflict("Reviewer required")
    reviewer = str(reviewer).strip()
    with store.lock():
        p = store.get(id)
        if p["state"] == "applied":
            return p
        _check_snapshot(p, expected_snapshot)
        if p["state"] not in ("pending", "applying", "needs_review"):
            raise Conflict("This proposal is no longer pending")
        if p["state"] != "pending" and p["reviewer"] != reviewer:
            raise Conflict("Only the original reviewer can resume a partial operation")
        op = p.get("operation", p.get("action"))
        if op not in WRITE_OPS:
            raise Conflict("Unknown or disallowed operation")
        if p["state"] == "pending":
            p["reviewer"], p["note"] = reviewer, note
        changes = p.get("changes", {})
        try:
            if op in WRITE_OPS:
                current = _validate(crm, p, op, changes)
                if op in ("create", "chow"):
                    new_id = _create(store, crm, p, op, changes)
                    if op == "chow":
                        # Reread after creation before touching the old record.
                        current = _validate(crm, p, op, changes)
                        _patch(store, crm, p, p["account_id"], current, {CHOW_FIELD: new_id})
                else:
                    _patch(store, crm, p, p["account_id"], current, changes)
            store._save(p, "applied")
        except Conflict as exc:
            store._save(p, "needs_review" if p["journal"] else "stale", str(exc))
            raise
        except (CRMError, OSError) as exc:
            store._save(p, "needs_review" if p["journal"] else "pending", str(exc))
            raise
        return store.get(id)


def reopen_confirmed_absent_create(store, crm, id, reviewer, *, stopped_previous_worker=False):
    """Operator-only recovery. Read twice, reopen for a NEW approval, never write CRM here.

    Use after a known stopped worker, a settled timeout, and no prior result.
    Routine discovery and ordinary retry never call this function.
    """
    if not stopped_previous_worker:
        raise Conflict("Confirm the prior writer has stopped before checking an absent create")
    with store.lock():
        p = store.get(id)
        j = p["journal"]
        if (p["operation"] != "create" or p["state"] not in {"applying", "needs_review"}
                or p["reviewer"] != reviewer or j.get("post") != "intent"
                or j.get("new_id") or j.get("patch") or j.get("prior_unconfirmed_post")):
            raise Conflict("This proposal cannot be reopened with the absent-create rule")
        previous = dt.datetime.fromisoformat(p["changed_at"])
        if (dt.datetime.now(dt.timezone.utc)-previous).total_seconds() < 120:
            raise Conflict("Allow at least two minutes for a prior request to settle")
        marker = f"[Bellhaven review {p['id']}]"
        for n in range(2):
            if any(_identity(a,p["changes"]) or marker in (a.get("note") or "")
                   for a in crm.list_accounts()):
                raise Conflict("A matching record or marker exists; use readback, not a second create")
            if n == 0:
                time.sleep(5)
        p["journal"] = {"prior_unconfirmed_post":{"intent_at":p["changed_at"],"absence_verified_at":_now(),
                            "verified_scans":2,"reviewer":reviewer}}
        store._save(p,"pending")
        return store.get(id)


def reopen_preflight_conflict(store, crm, id, reviewer):
    """Recheck a blocked, never-written operation before requesting a new review."""
    with store.lock():
        p = store.get(id)
        if (p["state"] != "stale" or p.get("reviewer") != reviewer or p["journal"]
                or p.get("operation") not in {"update", "duplicate", "chow"}):
            raise Conflict("Only a previous preflight with no write intent can be reopened")
        _validate(crm,p,p["operation"],p["changes"])
        p["journal"] = {"cleared_preflight":{"blocked_at":p["changed_at"],"checked_at":_now(),
                                          "previous_error":p.get("error"),"reviewer":reviewer}}
        store._save(p,"pending")
        return store.get(id)

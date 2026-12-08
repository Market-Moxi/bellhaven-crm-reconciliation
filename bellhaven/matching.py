"""Deterministic, read-only reconciliation of an official roster with CRM."""

from collections import Counter
from decimal import Decimal, InvalidOperation
import re
import unicodedata

ORG_NAMES = {"bellhaven", "bellhaven senior living", "bellhaven senior care",
             "bellhaven healthcare", "bellhaven health care",
             "bellhaven senior living group", "bellhaven health group"}
GUARDED = ("account_id", "name", "parent_id", "parent_name", "billing_street",
           "billing_city", "billing_state", "billing_zip", "care_type", "status",
           "lifetime_revenue", "outstanding_ar", "chow_current_account",
           "duplicate_of_account", "note")
FIELDS = {"name": "name", "street": "billing_street", "city": "billing_city",
          "state": "billing_state", "zip": "billing_zip", "care": "care_type"}
CARE_CATEGORIES = {"memory support": "Memory Care",
                   "short term rehabilitation nursing": "Skilled Nursing"}
ROSTER_ABSENCE_NOTE = ("Not listed in the official Bellhaven community roster. "
                       "Verify current affiliation before changing ownership or closing this account.")


def _norm(value):
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", text))


def _name(value):
    return re.sub(r"^(?:the )?bellhaven(?: (?:at|of))?\s+", "", _norm(value))


def _org(value):
    name = re.sub(r"\s+parent account$", "", _norm(value))
    return re.sub(r"\s+(?:llc|inc|corporation|corp|ltd)$", "", name)


def _street(value):
    replacements = {"street": "st", "road": "rd", "avenue": "ave",
                    "boulevard": "blvd", "drive": "dr", "lane": "ln",
                    "court": "ct", "highway": "hwy", "parkway": "pkwy",
                    "pike": "pk", "place": "pl", "circle": "cir", "trail": "trl",
                    "north": "n", "south": "s", "east": "e", "west": "w",
                    "northwest": "nw", "northeast": "ne",
                    "southwest": "sw", "southeast": "se"}
    return " ".join(replacements.get(x, x) for x in _norm(value).split())


def _zip(value):
    match = re.match(r"^(\d{5})(?:[- ]?\d{4})?$", str(value or "").strip())
    return match[1] if match else ""


def _po_box(value):
    return bool(re.match(r"^(?:p o|po|post office) box\b", _norm(value)))


def _money(value):
    if value is None or isinstance(value, bool) or not str(value).strip():
        return None
    raw = str(value).strip()
    if raw.startswith("(") and raw.endswith(")"):
        raw = "-" + raw[1:-1]
    if not re.fullmatch(r"[+-]?\$?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", raw):
        return None
    raw = raw.replace(",", "").replace("$", "")
    try:
        amount = Decimal(raw)
        return amount if amount.is_finite() else None
    except InvalidOperation:
        return None


def _score(site, acct):
    name = _name(site.get("name"))
    same_name = bool(name and name == _name(acct.get("name")))
    street = _street(site.get("street"))
    same_street = bool(street and street == _street(acct.get("billing_street")))
    postal = _zip(site.get("zip"))
    same_zip = bool(postal and postal == _zip(acct.get("billing_zip")))
    city = _norm(site.get("city"))
    same_city = bool(city and city == _norm(acct.get("billing_city")))
    state = _norm(site.get("state"))
    acct_state = _norm(acct.get("billing_state"))
    if state and acct_state and state != acct_state:
        return 0, False
    # A name by itself or a common street address without geography never
    # authorizes an edit. Leave plausible near misses available for review.
    score = 4 * same_name + 5 * same_street + 3 * same_zip + 2 * same_city
    decisive = (same_street and same_zip) or (
        same_name and same_city and (same_street or same_zip) and
        bool(state and state == acct_state))
    return score, decisive


def _proposal(kind, site=None, original=None, *, reason, operation="review_only",
              changes=None, candidates=None):
    website = dict(site) if site is not None else None
    old = dict(original) if original is not None else None
    evidence = {"original": old, "website": website}
    if candidates:
        evidence["candidates"] = [a.get("account_id") for a in candidates]
    return {
        "classification": kind,
        "subject": (website or old or {}).get("name") or "Unnamed account",
        "reason": reason, "evidence": evidence, "operation": operation,
        "account_id": old.get("account_id") if old else None,
        "changes": changes or {},
        "guard": {k: old.get(k) for k in GUARDED} if old else {},
    }


def _is_linked(acct):
    return bool(acct.get("duplicate_of_account") or acct.get("chow_current_account"))


def _seen_status(acct):
    return _norm(acct.get("status"))


def _new(site, parent):
    row = {new: site[old] for old, new in FIELDS.items() if site.get(old)}
    if isinstance(row.get("care_type"), (list, tuple)):
        row["care_type"] = ", ".join(dict.fromkeys(
            CARE_CATEGORIES.get(_norm(v), v) for v in row["care_type"]))
    row.update(parent_id=parent["account_id"], status="Active")
    return row


def _same_value(key, left, right):
    if key == "care_type":
        def care(v):
            values = v if isinstance(v, (list, tuple)) else re.split(r"[,;/|]", str(v or ""))
            return {_norm(item) for item in values if _norm(item)}
        return care(left) == care(right)
    if key == "billing_street":
        return _street(left) == _street(right)
    if key == "billing_zip":
        return _zip(left) == _zip(right)
    return str(left or "").strip() == str(right or "").strip()


def propose(locations: list[dict], accounts: list[dict]) -> list[dict]:
    """Return proposed actions, never mutate inputs or perform CRM writes."""
    rows = sorted(accounts, key=lambda a: (str(a.get("account_id") or ""), _norm(a.get("name"))))
    counts = Counter(a.get("account_id") for a in rows if a.get("account_id"))
    parents = [a for a in rows if _org(a.get("name")) in ORG_NAMES
               and not a.get("parent_id") and not _is_linked(a)
               and _seen_status(a) not in {"inactive", "closed"}
               and a.get("account_id") and counts[a["account_id"]] == 1]
    parent = parents[0] if len(parents) == 1 else None
    parents_ids = {p["account_id"] for p in parents}
    site_rows = [a for a in rows if a.get("account_id") not in parents_ids]
    output, touched = [], set()
    # Compute claim counts first to detect two website records sharing one CRM.
    def site_key(s):
        return (_name(s.get("name")), _street(s.get("street")),
                _norm(s.get("city")), _norm(s.get("state")), _zip(s.get("zip")))
    keys = Counter(map(site_key, locations))
    candidates_by_site = []
    claims = Counter()
    for site in locations:
        scored = [(_score(site, a), a) for a in site_rows]
        site_name, site_street = _name(site.get("name")), _street(site.get("street"))
        def genuinely_plausible(a):
            site_state, crm_state = _norm(site.get("state")), _norm(a.get("billing_state"))
            # Identically named facilities in different states with explicitly
            # different street and ZIP corroborate distinct entities.
            distinct = (site_state and crm_state and site_state != crm_state and
                        site_street and _street(a.get("billing_street")) and
                        site_street != _street(a.get("billing_street")) and
                        _zip(site.get("zip")) and _zip(a.get("billing_zip")) and
                        _zip(site.get("zip")) != _zip(a.get("billing_zip")))
            return not distinct and site_name and site_name == _name(a.get("name"))
        plausible = sorted(((score, strong, a) for (score, strong), a in scored
                            if strong or genuinely_plausible(a)
                            or (score >= 4 and site_street and
                                site_street == _street(a.get("billing_street")))),
                           key=lambda item: -item[0])
        candidates_by_site.append(plausible)
        claims.update(a.get("account_id") for _, strong, a in plausible if strong)

    for site, candidates in zip(locations, candidates_by_site):
        rows_here = [a for _, _, a in candidates]
        touched.update(a.get("account_id") for a in rows_here)
        strong = [a for _, certain, a in candidates if certain]
        complete = all(site.get(k) for k in ("name", "street", "city", "state", "zip", "source_url"))
        if (not complete or not _zip(site.get("zip")) or _po_box(site.get("street"))
                or keys[site_key(site)] > 1):
            output.append(_proposal("ambiguous_website", site, reason="Incomplete or repeated roster evidence.",
                                    candidates=rows_here))
            continue
        if not parent:
            output.append(_proposal("parent_uncertain", site, reason="No unique Bellhaven parent account.",
                                    candidates=parents or rows_here))
            continue
        pid = parent["account_id"]
        if not candidates:
            output.append(_proposal("missing_account", site, reason="Official roster site has no plausible CRM record.",
                                    operation="create", changes=_new(site, parent)))
            continue
        if not strong or any(not a.get("account_id") or counts[a["account_id"]] != 1
                             or claims[a["account_id"]] != 1 for a in strong):
            output.append(_proposal("ambiguous_match", site, reason="No unique, independently corroborated CRM identity.",
                                    candidates=rows_here))
            continue
        live = [a for a in strong if not _is_linked(a)]
        current = [a for a in live if a.get("parent_id") == pid and _seen_status(a) == "active"]
        historical = [a for a in strong if _is_linked(a)]

        # A linked historical record never gets picked as the active successor.
        if not live:
            output.append(_proposal("historical_link", site, strong[0],
                                    reason="Historical/duplicate link exists; no confirmed live successor.",
                                    candidates=rows_here))
            continue
        exact_raw = [a for a in current if all(
            _norm(site.get(source)) == _norm(a.get(field)) for source, field in
            (("name", "name"), ("street", "billing_street"), ("city", "billing_city"),
             ("state", "billing_state"), ("zip", "billing_zip")))]
        if len(live) > 1 and len(current) != 1 and len(exact_raw) != 1:
            output.append(_proposal("ambiguous_match", site, reason="Multiple equally actionable site records.",
                                    candidates=rows_here))
            continue
        chosen = current[0] if len(current) == 1 else exact_raw[0] if exact_raw else live[0]
        if any(a.get("chow_current_account") and a.get("chow_current_account") != chosen["account_id"]
               for a in historical):
            output.append(_proposal("historical_link", site, chosen,
                                    reason="An existing successor link points elsewhere; review before editing.",
                                    candidates=rows_here))
            continue
        if _seen_status(chosen) not in {"active", ""}:
            output.append(_proposal("inactive_roster_match", site, chosen,
                                    reason="Roster matches a non-active account; confirm status before reactivation or creation."))
            continue
        wrong_parent = chosen.get("parent_id") != pid
        if wrong_parent:
            if len(live) > 1 or historical or len(rows_here) > 1:
                output.append(_proposal("parent_move_review", site, chosen,
                                        reason="Potentially related CRM records could be CHOW successors; check them first.",
                                        candidates=rows_here))
                continue
            lifetime, ar = (_money(chosen.get(k)) for k in ("lifetime_revenue", "outstanding_ar"))
            if lifetime is None or ar is None or lifetime < 0 or ar < 0:
                output.append(_proposal("financial_review", site, chosen,
                                        reason="Missing, invalid or inconsistent balances; do not move billing history."))
                continue
            if lifetime > 0 and ar > 0:
                output.append(_proposal("chow", site, chosen, reason="Parent change with positive revenue and open A/R; create a new current account and preserve historical billing.",
                                        operation="chow", changes=_new(site, parent)))
                continue

        desired = _new(site, parent)
        desired.pop("status")
        changes = {k: v for k, v in desired.items()
                   if not _same_value(k, chosen.get(k), v)}
        kind = "reparent" if wrong_parent else ("correct_account" if changes else "current_account")
        output.append(_proposal(kind, site, chosen, reason=(f"Official roster corroborates {', '.join(changes)}." if changes
                                else "Official roster and current CRM account agree."),
                                operation="update" if changes else "noop", changes=changes))

        for other in live:
            if other is chosen:
                continue
            exact = _score(site, other)[0] == 14 and _score(site, chosen)[0] == 14
            safe = (exact and (_seen_status(other) == "inactive" or (
                    len(exact_raw) == 1 and exact_raw[0] is chosen and _seen_status(other) == "active")) and
                    other.get("parent_id") == pid and
                    all(_money(other.get(k)) == 0 for k in ("lifetime_revenue", "outstanding_ar")))
            # Two active twins need one uniquely website-exact record; a
            # zero-history twin also needs identical normalized site identity.
            output.append(_proposal("duplicate_candidate", site, other,
                                    reason="Other matching account has conflicting status, parent, or billing evidence."
                                    if not safe else "Zero-history exact twin of verified current account.",
                                    operation="duplicate" if safe else "review_only",
                                    changes={"status": "Inactive", "duplicate_of_account": chosen["account_id"]}
                                    if safe else None))
    for acct in site_rows:
        if acct.get("account_id") in touched or _is_linked(acct):
            continue
        if acct.get("parent_id") in parents_ids or _org(acct.get("parent_name")) in ORG_NAMES:
            old_note = str(acct.get("note") or "")
            current_status = _seen_status(acct)
            if not parent or not locations or current_status not in {"active", "needs review"}:
                output.append(_proposal("crm_only", original=acct, reason=ROSTER_ABSENCE_NOTE))
                continue
            changes = {}
            if current_status != "needs review":
                changes["status"] = "Needs Review"
            if ROSTER_ABSENCE_NOTE not in old_note:
                changes["note"] = old_note + ("\n" if old_note else "") + ROSTER_ABSENCE_NOTE
            output.append(_proposal("crm_only", original=acct, reason=ROSTER_ABSENCE_NOTE,
                                    operation="update" if changes else "noop", changes=changes))
    return output

"""Read-only discovery. Running this command never calls a CRM write endpoint."""
import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from .core import CRM, Store
from .matching import propose
from .scrape import scrape

DEFAULT_BASE = "https://analyst-assessment-production.up.railway.app"
DEFAULT_DB = os.environ.get("BELLHAVEN_DB", "state/review.sqlite3")

def build_queue(base_url: str, db_path: str, *, snapshot: str | None = None) -> dict:
    # Fetch both complete datasets before touching the durable queue. A failed scrape
    # must not turn every temporarily missing location into a removal proposal.
    locations = scrape(base_url)
    if not locations or len(locations) < 10:
        raise ValueError("Site coverage suspiciously small; no queue update")
    if len({l["source_url"] for l in locations}) != len(locations):
        raise ValueError("Duplicate source location URLs; no queue update")
    accounts = CRM.from_env().list_accounts()
    if not accounts or len({str(a["account_id"]) for a in accounts}) != len(accounts):
        raise ValueError("CRM snapshot incomplete or repeated IDs; no queue update")
    proposals = propose(locations, accounts)
    Path(db_path).expanduser().parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    store = Store(db_path)
    store.upsert(proposals)
    counts = dict(Counter(p["state"] for p in store.list()))
    if snapshot:
        dest=Path(snapshot)
        tmp=dest.with_suffix(dest.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600)) as f:
            json.dump({"locations":locations,"accounts":accounts,"proposals":proposals}, f, indent=2)
        os.replace(tmp,dest)
    return {"scraped_locations":len(locations), "crm_accounts":len(accounts),
            "classifications":dict(Counter(p["classification"] for p in proposals)),
            "operations":dict(Counter(p["operation"] for p in proposals)), "queue":counts}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--site", default=os.environ.get("BELLHAVEN_BASE_URL",DEFAULT_BASE))
    p.add_argument("--db", default=DEFAULT_DB)
    p.add_argument("--private-snapshot", help="Optional private diagnostics file: contains account data; do not share.")
    args=p.parse_args()
    try:
        print(json.dumps(build_queue(args.site,args.db,snapshot=args.private_snapshot),indent=2))
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"Discovery stopped: {exc}",file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())

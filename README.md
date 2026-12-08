# Bellhaven CRM reconciliation

A daily, approval-first reconciliation of Bellhaven's public community roster to its isolated CRM. Requires Python 3.10+; the pipeline and review server use only the standard library.

## Run locally
Clone or download this repository and open a terminal at the repository root. Set your own assessment token in the process environment. Do not copy a real token into this repository, screenshots, or other artifacts.

```bash
export BELLHAVEN_TOKEN='your-token'
mkdir -p state
python -m bellhaven.pipeline --db state/review.sqlite3
python -m bellhaven.review --db state/review.sqlite3 --port 8765
```

On PowerShell, use `$env:BELLHAVEN_TOKEN = 'your-token'` and `New-Item -ItemType Directory -Force state` instead of the first two lines. Use the same SQLite file for discovery and review. Open **http://127.0.0.1:8765/** (not a public server).

Choose **Pending** in the state filter. Read the source website URL, CRM record and proposed field changes in each card. Enter a reviewer name and optional rationale. **Approve & apply** persists approval, checks live before-state and billing constraints, submits just the approved operation, then verifies the record. **Reject** saves the decision locally and sends no CRM request. **Open live CRM record** performs a fresh readback after an applied decision. GET requests, refreshes, and scans never mutate the CRM. The UI binds each submitted decision to the exact rendered evidence snapshot.

## Daily schedule
Use the example in [ops/daily.cron.example](bellhaven/ops/daily.cron.example) after adjusting paths, creating a private persistent `state/` directory, and putting the token in a protected environment file. The schedule **is not installed**. Only the read-only discovery command runs at 6:15 a.m. Eastern. Approvals remain manual. Keep the SQLite file and its journal on a local or properly locking persistent volume; recreating an empty database loses past decline decisions.

## Reruns and failure modes
- Decisions are stored under stable proposal fingerprints; identical approved/rejected work is not reopened. Legitimately different evidence and requested changes can produce a new proposal.
- Discovery validates coverage and pagination before changing the queue. A scrape failure does not imply locations vanished.
- A stale CRM guard stops application. CRM writes are checked by reading back the exact approved fields. A local lock protects concurrent reviews using the same database. The API has no documented server-side compare-and-swap, so no local tool can make unrelated CRM clients atomic.
- CHOW has two steps: create a new current account, then patch only the old account’s successor pointer. If the first response is lost, a durable marker and journal allow readback to recover the unique result. The tool never blindly repeats a POST. An unresolved case stays visible for verification. Do not manually overwrite an already-set successor or retry by creating another account.
- No merge or delete is available. Only permitted account fields are writable; contacts are not changed.

## Validation
```bash
python -m unittest discover -s bellhaven/tests -v
```

See [METHOD.md](bellhaven/METHOD.md) for matching and billing decisions and [RESULTS.md](bellhaven/RESULTS.md) for the live-run audit. The bundle intentionally excludes credentials, internal snapshots, and raw account/contact exports.

## Assessment deliverables

- [Complete assessment writeup](Bellhaven-Assessment-Writeup.md)
- [Two-minute review demo](https://drive.google.com/file/d/1COzcc3ILc3NvyRU5jFDZkBsH1dT_Jb_Q/view?usp=sharing)

import os
import tempfile
import unittest
from unittest.mock import patch

from bellhaven.core import (CRM, Conflict, Store, UncertainWrite, apply_proposal,
    review_snapshot, reopen_confirmed_absent_create, reopen_preflight_conflict)

OLD = dict(account_id="old", name="Bellhaven Pines", billing_street="10 Main",
           billing_zip="01234", parent_id="legacy", lifetime_revenue=100,
           outstanding_ar=20, status="Active", chow_current_account=None, note="do not edit")
NEW = dict(name=OLD["name"], billing_street=OLD["billing_street"], billing_zip=OLD["billing_zip"],
           parent_id="verified-parent", status="Active")

class FakeCRM:
    def __init__(self):
        self.rows = {"old": dict(OLD)}
        self.requests = []
        self.post = "normal"
        self.patch_fail = False

    def get_account(self, account_id):
        return dict(self.rows[account_id])

    def list_accounts(self):
        return list(map(dict, self.rows.values()))

    def create_account(self, fields):
        self.requests.append(("POST", dict(fields)))
        if self.post != "lost-no-effect":
            self.rows["new"] = dict(fields, account_id="new")
        if self.post != "normal":
            raise UncertainWrite("ambiguous")
        return self.get_account("new")

    def patch_account(self, account_id, fields):
        self.requests.append(("PATCH", account_id, dict(fields)))
        if self.patch_fail:
            raise UncertainWrite("ambiguous")
        self.rows[account_id].update(fields)
        return self.get_account(account_id)

class CoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("BELLHAVEN_TEST_TMP"))
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(os.path.join(self.tmp.name, "reviews.db"))
        self.crm = FakeCRM()

    def propose(self, operation="chow", changes=None, account_id="old", **kwargs):
        p = dict(operation=operation, classification=operation, account_id=account_id,
                 subject="Bellhaven Pines", guard=dict(OLD), changes=dict(NEW) if changes is None else changes,
                 evidence={"website": "official roster"})
        p.update(kwargs)
        self.store.upsert([p])
        return next(row for row in self.store.list() if row["classification"] == operation)

    def test_chow_preserves_old_and_verifies(self):
        p = self.propose()
        self.crm.post = "lost-effect"
        result = apply_proposal(self.store, self.crm, p["id"], "owner")
        self.assertEqual(result["state"], "applied")
        self.assertEqual(self.crm.rows["old"], dict(OLD, chow_current_account="new"))
        self.assertEqual(self.crm.rows["new"]["parent_id"], NEW["parent_id"])
        self.assertIn(p["id"], self.crm.rows["new"]["note"])
        self.assertEqual(self.crm.requests[-1], ("PATCH", "old", {"chow_current_account": "new"}))

    def test_unresolved_post_never_repeated(self):
        p = self.propose()
        self.crm.post = "lost-no-effect"
        for _ in range(2):
            with self.assertRaises(UncertainWrite):
                apply_proposal(self.store, self.crm, p["id"], "owner")
        self.assertEqual([r[0] for r in self.crm.requests], ["POST"])
        self.assertEqual(self.store.get(p["id"])["state"], "needs_review")

    def test_resume_failed_chow_patch_does_not_create_again(self):
        p = self.propose()
        self.crm.patch_fail = True
        with self.assertRaises(UncertainWrite):
            apply_proposal(self.store, self.crm, p["id"], "owner")
        self.crm.patch_fail = False
        with self.assertRaises(Conflict):
            apply_proposal(self.store, self.crm, p["id"], "someone else")
        result = apply_proposal(self.store, self.crm, p["id"], "owner")
        self.assertEqual(result["state"], "applied")
        self.assertEqual(sum(r[0] == "POST" for r in self.crm.requests), 1)

    def test_finance_guard_and_no_reparent(self):
        p = self.propose(operation="update", changes={"parent_id":"verified-parent"})
        with self.assertRaises(Conflict):
            apply_proposal(self.store, self.crm, p["id"], "owner")
        self.assertFalse(self.crm.requests)

    def test_reparent_with_open_ar_and_no_lifetime_revenue(self):
        self.crm.rows["old"]["lifetime_revenue"] = 0
        p = self.propose(operation="update", changes={"parent_id":"verified-parent"},
                         guard=self.crm.get_account("old"))
        self.assertEqual(apply_proposal(self.store, self.crm, p["id"], "owner")["state"], "applied")
        self.assertEqual(self.crm.requests, [("PATCH", "old", {"parent_id":"verified-parent"})])

    def test_duplicate_uses_normalized_identity_and_zero_finance(self):
        self.crm.rows["old"].update(lifetime_revenue=0, outstanding_ar=0,
            duplicate_of_account=None, billing_street="36 W. Main St.")
        self.crm.rows["current"] = dict(self.crm.rows["old"], account_id="current",
                                        billing_street="36 West Main Street", billing_zip="01234-1111")
        fields = {"status": "Inactive", "duplicate_of_account": "current"}
        p = self.propose(operation="duplicate", changes=fields, guard=self.crm.get_account("old"))
        self.assertEqual(apply_proposal(self.store, self.crm, p["id"], "owner")["state"], "applied")
        self.assertEqual(self.crm.requests, [("PATCH", "old", fields)])

    def test_decision_fingerprint_and_snapshot(self):
        p = self.propose()
        s = review_snapshot(p)
        self.assertEqual(p["id"], self.propose(evidence={"new": "document"})["id"])
        with self.assertRaises(Conflict):
            self.store.reject(p["id"], "owner", expected_snapshot=s)
        self.store.upsert([])
        self.assertEqual(self.store.get(p["id"])["state"], "stale")
        self.assertEqual(self.propose()["state"], "pending")
        self.store.reject(p["id"], "owner", note="verified no change")
        self.assertEqual(self.propose()["state"], "rejected")
        self.assertEqual(self.propose(operation="noop", changes={})["state"], "informational")

    def test_origin_and_safe_methods(self):
        with self.assertRaises(ValueError):
            CRM("token", "https://unapproved.example/")
        p = self.propose(operation="delete")
        with self.assertRaises(Conflict):
            apply_proposal(self.store, self.crm, p["id"], "owner")
        self.assertFalse(self.crm.requests)

    def test_explicit_absent_create_recovery_only_reopens(self):
        p=self.propose(operation='create', account_id=None)
        self.crm.post='lost-no-effect'
        with self.assertRaises(UncertainWrite):
            apply_proposal(self.store,self.crm,p['id'],'owner')
        with self.store._db() as db:
            db.execute("UPDATE proposals SET changed_at=? WHERE id=?",('2000-01-01T00:00:00+00:00',p['id']))
        with self.assertRaises(Conflict):
            reopen_confirmed_absent_create(self.store,self.crm,p['id'],'owner')
        with patch('bellhaven.core.time.sleep'):
            q=reopen_confirmed_absent_create(self.store,self.crm,p['id'],'owner',stopped_previous_worker=True)
        self.assertEqual(q['state'],'pending')
        self.assertEqual(q['journal']['prior_unconfirmed_post']['verified_scans'],2)
        self.assertEqual(len(self.crm.requests),1)
        self.crm.post='normal'
        self.assertEqual(apply_proposal(self.store,self.crm,p['id'],'owner')['state'],'applied')
        self.assertEqual(len(self.crm.requests),2)

    def test_blocked_preflight_recovery_rechecks_and_never_writes(self):
        p=self.propose()
        p['reviewer']='owner'
        self.store._save(p,'stale','prior client rejected an empty link')
        self.crm.rows['old']['outstanding_ar']=30
        with self.assertRaises(Conflict):
            reopen_preflight_conflict(self.store,self.crm,p['id'],'owner')
        self.crm.rows['old']['outstanding_ar']=20
        self.assertEqual(reopen_preflight_conflict(self.store,self.crm,p['id'],'owner')['state'],'pending')
        self.assertEqual(self.crm.requests,[])

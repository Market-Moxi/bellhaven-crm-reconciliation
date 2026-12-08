import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest.mock import patch
from bellhaven.core import review_snapshot
from bellhaven.review import ReviewServer

class ReviewIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.server = ReviewServer(Path(self.tmp.name) / "review.sqlite3", 0)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        th = threading.Thread(target=self.server.serve_forever, daemon=True)
        th.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.server.store.upsert([{"classification":"test","operation":"update","subject":"Demo Case",
                                   "account_id":"mock","changes":{"name":"New Name"},
                                   "guard":{"name":"Old Name"},"evidence":{"website":"https://example.com/evidence"}}])
        self.proposal = self.server.store.list()[0]

    def post(self, action, *, csrf=None, origin=None, snapshot=None):
        data = urllib.parse.urlencode({
            "id": self.proposal["id"],
            "csrf": self.server.csrf if csrf is None else csrf,
            "reviewer":"Evidence Reviewer",
            "note":"Observed",
            "action":action,
            "expected_snapshot":review_snapshot(self.proposal) if snapshot is None else snapshot,
        }).encode()
        request=urllib.request.Request(self.base+"/review",data=data,
               headers={"Content-Type":"application/x-www-form-urlencoded", "Origin":origin or self.base})
        return urllib.request.urlopen(request,timeout=5)

    def test_get_and_reject_never_initialize_crm(self):
        with patch("bellhaven.review.CRM.from_env") as crm:
            with urllib.request.urlopen(self.base+"/",timeout=5) as resp:
                self.assertIn(b"Demo Case",resp.read())
                self.assertEqual(resp.headers["Referrer-Policy"],"same-origin")
            with self.post("reject") as resp:
                self.assertEqual(resp.status,200)
            self.assertEqual(self.server.store.get(self.proposal["id"])["state"],"rejected")
            crm.assert_not_called()

    def test_forged_controls_are_rejected_before_crm_access(self):
        with patch("bellhaven.review.CRM.from_env") as crm:
            for kwargs in ({"csrf":"fake"},{"origin":"https://example.com"}):
                with self.assertRaises(urllib.error.HTTPError) as err:
                    self.post("approve",**kwargs)
                self.assertEqual(err.exception.code,403)
            crm.assert_not_called()
            self.assertEqual(self.server.store.get(self.proposal["id"])["state"],"pending")

    def test_explicit_approval_passes_review_snapshot(self):
        with patch("bellhaven.review.CRM.from_env") as crm, patch("bellhaven.review.apply_proposal") as apply:
            apply.return_value={"state":"applied"}
            with self.post("approve") as resp:
                self.assertIn(b"Apply returned: applied.",resp.read())
            apply.assert_called_once_with(self.server.store,crm.return_value,self.proposal["id"],
                 "Evidence Reviewer","Observed",expected_snapshot=review_snapshot(self.proposal))

if __name__ == "__main__":
    unittest.main()

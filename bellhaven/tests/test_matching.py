import copy
import unittest

from bellhaven.matching import propose


PARENT = {"account_id": "b", "name": "Bellhaven Senior Living", "status": "Active"}
LOCATION = {
    "name": "Bellhaven at Oak Hills", "street": "200 North Market Street",
    "city": "Riverton", "state": "OH", "zip": "43551",
    "care": ["Assisted Living"], "source_url": "https://example.org/oak",
}


def account(**changes):
    data = {
        "account_id": "a", "name": LOCATION["name"], "parent_id": "b",
        "parent_name": PARENT["name"], "status": "Active", "lifetime_revenue": "0.00",
        "outstanding_ar": "0.00", "billing_street": "200 N Market St",
        "billing_city": "Riverton", "billing_state": "OH", "billing_zip": "43551-1234",
        "care_type": "Assisted Living",
    }
    data.update(changes)
    return data


class MatchingTests(unittest.TestCase):
    def test_equivalent_account_is_noop(self):
        result = propose([LOCATION], [PARENT, account()])
        self.assertEqual(result[0]["operation"], "noop")
        self.assertEqual(len(result), 1)

    def test_same_address_allows_name_correction(self):
        result = propose([LOCATION], [PARENT, account(name="Old Oak Care")])[0]
        self.assertEqual(result["operation"], "update")
        self.assertEqual(result["changes"], {"name": LOCATION["name"]})
        self.assertEqual(result["guard"]["name"], "Old Oak Care")

    def test_positive_lifetime_and_ar_requires_chow(self):
        old = account(parent_id="old", parent_name="Old Operator",
                      lifetime_revenue="$12,000.55", outstanding_ar="100.01")
        before = copy.deepcopy(old)
        result = propose([LOCATION], [PARENT, old])[0]
        self.assertEqual(result["operation"], "chow")
        self.assertEqual(result["account_id"], "a")
        self.assertEqual(result["changes"]["parent_id"], "b")
        self.assertNotIn("outstanding_ar", result["changes"])
        self.assertEqual(result["guard"]["outstanding_ar"], "100.01")
        self.assertEqual(old, before)

    def test_zero_history_or_paid_balance_permits_reparent(self):
        for lifetime, ar in (("0.00", "0.00"), ("1000.00", "0.00"), ("0.00", "25.00")):
            with self.subTest(lifetime=lifetime, ar=ar):
                result = propose([LOCATION], [PARENT, account(
                    parent_id="old", lifetime_revenue=lifetime, outstanding_ar=ar)])[0]
                self.assertEqual(result["operation"], "update")
                self.assertEqual(result["changes"]["parent_id"], "b")

    def test_financial_uncertainty_fails_closed(self):
        for changes in (
            {"lifetime_revenue": None}, {"outstanding_ar": "NaN"},
            {"outstanding_ar": "unknown"},
            {"outstanding_ar": "-0.10"}, {"outstanding_ar": True},
        ):
            with self.subTest(changes=changes):
                row = account(parent_id="old", **changes)
                self.assertEqual(propose([LOCATION], [PARENT, row])[0]["operation"], "review_only")

    def test_existing_chow_successor_prevents_second_creation(self):
        old = account(parent_id="old", chow_current_account="new", outstanding_ar="900")
        new = account(account_id="new")
        self.assertEqual(propose([LOCATION], [PARENT, old, new])[0]["operation"], "noop")
        self.assertEqual(propose([LOCATION], [PARENT, old])[0]["operation"], "review_only")

    def test_two_active_matching_accounts_are_ambiguous(self):
        rows = [PARENT, account(), account(account_id="s")]
        self.assertEqual(propose([LOCATION], rows)[0]["operation"], "review_only")
        self.assertEqual(propose([LOCATION], rows), propose([LOCATION], list(reversed(rows))))

    def test_inactive_exact_zero_history_duplicate_may_be_linked(self):
        rows = [PARENT, account(), account(account_id="s", status="Inactive")]
        outcome = propose([LOCATION], rows)
        self.assertEqual(outcome[1]["operation"], "duplicate")
        self.assertEqual(outcome[1]["changes"], {"status": "Inactive", "duplicate_of_account": "a"})

    def test_website_exact_raw_address_breaks_zero_history_twin_tie(self):
        website_exact = account(account_id="s", billing_street=LOCATION["street"],
                                billing_zip=LOCATION["zip"])
        outcome = propose([LOCATION], [PARENT, account(), website_exact])
        self.assertEqual(outcome[0]["account_id"], "s")
        self.assertEqual(outcome[1]["account_id"], "a")
        self.assertEqual(outcome[1]["operation"], "duplicate")

    def test_parent_marker_and_multi_care_use_native_write_fields(self):
        parent = {**PARENT, "name": "Bellhaven Senior Living (Parent Account)"}
        loc = dict(LOCATION, care=["Assisted Living", "Memory Support"])
        row = propose([loc], [parent])[0]["changes"]
        self.assertNotIn("parent_name", row)
        self.assertEqual(row["care_type"], "Assisted Living, Memory Care")

    def test_positive_history_blocks_duplicate_link(self):
        rows = [PARENT, account(), account(account_id="s", status="Inactive", lifetime_revenue="10")]
        self.assertEqual(propose([LOCATION], rows)[1]["operation"], "review_only")

    def test_absence_cannot_deactivate_crm_record(self):
        result = propose([], [PARENT, account()])[0]
        self.assertEqual(result["operation"], "review_only")
        self.assertEqual(result["changes"], {})

    def test_complete_roster_absence_flags_review_without_disturbing_billing(self):
        old = account(name="Bellhaven Lakeside", billing_street="88 Second St",
                      lifetime_revenue="1000", outstanding_ar="400", note="Collection note.")
        result = next(r for r in propose([LOCATION], [PARENT, old])
                      if r["classification"] == "crm_only")
        self.assertEqual(result["operation"], "update")
        self.assertEqual(set(result["changes"]), {"status", "note"})
        self.assertEqual(result["changes"]["status"], "Needs Review")
        self.assertTrue(result["changes"]["note"].startswith("Collection note.\n"))
        repeated = next(r for r in propose([LOCATION], [PARENT, {**old, **result["changes"]}])
                        if r["classification"] == "crm_only")
        self.assertEqual(repeated["operation"], "noop")

    def test_missing_account_can_be_created_only_with_unique_parent_and_evidence(self):
        self.assertEqual(propose([LOCATION], [PARENT])[0]["operation"], "create")
        second = {**PARENT, "account_id": "p2", "name": "Bellhaven LLC"}
        self.assertEqual(propose([LOCATION], [PARENT, second])[0]["operation"], "review_only")
        self.assertEqual(propose([dict(LOCATION, source_url="")], [PARENT])[0]["operation"], "review_only")

    def test_name_only_is_not_enough_to_edit(self):
        row = account(billing_street="922 Unknown Rd", billing_city="", billing_zip="")
        self.assertEqual(propose([LOCATION], [PARENT, row])[0]["operation"], "review_only")

    def test_corroborated_address_can_correct_zip(self):
        result = propose([LOCATION], [PARENT, account(billing_zip="43552")])[0]
        self.assertEqual(result["changes"], {"billing_zip": "43551"})

    def test_same_name_in_another_state_does_not_prevent_create(self):
        out_of_state = account(parent_id="other", billing_street="99 Broad St",
                               billing_city="Denver", billing_state="CO", billing_zip="80014")
        self.assertEqual(propose([LOCATION], [PARENT, out_of_state])[0]["operation"], "create")

    def test_post_office_box_is_not_used_to_replace_physical_address(self):
        result = propose([dict(LOCATION, street="P.O. Box 14")], [PARENT, account()])[0]
        self.assertEqual(result["operation"], "review_only")

    def test_multiple_website_claims_are_not_written(self):
        other = dict(LOCATION, name="Different Site")
        self.assertTrue(all(row["operation"] == "review_only"
                            for row in propose([LOCATION, other], [PARENT, account()])))


if __name__ == "__main__":
    unittest.main()

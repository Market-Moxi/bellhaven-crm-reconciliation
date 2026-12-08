# Live run results — December 8, 2026

The 35-community roster was reconciled against 121 original CRM accounts. Each write below was explicitly approved in the review app and then verified against the live CRM.

| Decision | Count |
|---|---:|
| Existing-record updates | 16 |
| New facilities | 4 |
| Billing-protected CHOW workflows | 2 |
| Duplicate linked and made inactive | 1 |
| Live write decisions verified | 23 |
| Rejected for insufficient identity or ownership evidence | 5 |

The CRM now contains **127 accounts**, six more than the baseline. The six are exactly the four new facility records and the two CHOW successors. Marietta and Tiffin each retain their original parent and all old account fields except the successor pointer and the CRM-managed update timestamp. No unrelated account changed.

**Repeat run:** The same persistent review database retained all 23 applied and five rejected decisions. A second live scrape and CRM read produced **zero pending changes**. No daily job is scheduled or running.

## Reviewed cases

| Disposition | Case | Verified change or reason |
|---|---|---|
| CHOW | Bellhaven of Marietta | Website matches exact facility address; positive revenue and open AR require a new Bellhaven successor. Original empty link reverified. |
| CHOW | Bellhaven of Tiffin | Exact facility address. Revenue and open AR are positive; preserve original Cedar Trail account and link newly created Bellhaven successor. |
| Created | Amberly Manor | Official Hudson location differs from Colorado. Prior writer stopped and two live reads verified no Hudson result. Fresh approval. |
| Created | Bellhaven at Union Square | Official new 118 Union Square Drive location. The similarly named record is at a different New Albany street. |
| Created | Bellhaven of Batavia | Official Batavia detail and its full physical address; no plausible CRM match. |
| Created | Bellhaven of Carlisle | Official Carlisle detail and its full physical address; no plausible CRM match. |
| Duplicate linked | Bellhaven of Owosso | Owosso twin normalized to same exact site; both show zero revenue and AR. Prefer the exact public spelling of the survivor. |
| Updated | Bellhaven Care Center of Alliance | Absent from all 35 verified current communities. Flag for review only; retain parent and financial history. |
| Updated | Bellhaven Crossings of Lima | Official site corroborates the exact Lima account. Open AR is zero; direct reparent under SOP. |
| Updated | Bellhaven Healthcare Centre of Ashland | Official Ashland name, same physical address and ZIP. Correct name only. |
| Updated | Bellhaven Meadows of Findlay | Official homepage detail confirms address and dual care; no outstanding AR. Reparent the existing account. |
| Updated | Bellhaven Rehabilitation & Nursing of Grove City | Official Grove City name, same physical address and ZIP. Correct name only. |
| Updated | Bellhaven Shores of Erie | Canonical Bellhaven Erie facility and public detail explicitly shows both care offerings. Leave other parent’s row alone. |
| Updated | Bellhaven Willow Creek | Same Willow Creek address and ZIP under Bellhaven; website supplies current facility name. |
| Updated | Bellhaven at Sycamore Ridge | Same Sycamore Ridge address and ZIP under Bellhaven; website supplies official name. |
| Updated | Bellhaven of Ashtabula | Exact Ashtabula name and locality; published facility street replaces nonphysical PO box. Zero billing history and AR. |
| Updated | Bellhaven of Chagrin Falls | Site corroborates 150 River Street, same ZIP; rename the older Riverbend entry already under Bellhaven. |
| Updated | Bellhaven of Chesterton | Northwest and NW normalize identically. Same physical Chesterton address and ZIP under Bellhaven; rename, no new record. |
| Updated | Bellhaven of Coldwater | Absent from all 35 verified current communities. Flag for review only; retain parent and financial history. |
| Updated | Bellhaven of Portsmouth | Official Portsmouth name, street, city and state all agree; only ZIP differs. Correct ZIP only. |
| Updated | Bellhaven of Sandusky | Absent from full roster and has open AR. Flag only; leave parent, balance and billing history untouched. |
| Updated | Bellhaven of Zanesville | Exact Zanesville address and ZIP. Website confirms Bellhaven name, zero open AR; reparent existing row. |
| Updated | The Arbors at Bellhaven - Dayton | Same Dayton address and ZIP; use the official Arbors at Bellhaven display name. |
| Rejected, no write | Bellhaven Gardens of Monroe | Shared Monroe street address, but different organization/name and no independent evidence of a duplicate or transfer. No write. |
| Rejected, no write | Bellhaven Gardens of Monroe | Same physical address, different operator. No ownership evidence to mark the other record inactive. |
| Rejected, no write | Bellhaven Shores of Erie | Harborview Erie row is under a different organization. The recognized Bellhaven row already exists; no proof of historical ownership change. |
| Rejected, no write | Bellhaven of Kettering | Three current records at the address disagree on ownership; do not merge or relink without independent confirmation. |
| Rejected, no write | Bellhaven of Port Clinton | Same Port Clinton address but different organization and brand; no corroboration for inactivating the historical candidate. |

One first create attempt timed out before a result was known. The prior worker was stopped; after the request had settled, two fresh full scans found neither a matching record nor the write marker. The original attempt was retained in the audit, and a fresh explicit approval created exactly one verified Hudson record. An early CHOW preflight blocked on an empty-string successor field; after correcting that guard and rechecking the unchanged legacy account, a new explicit approval completed the CHOW. Neither issue caused a duplicate.

## Demo

[119-second approved/rejected workflow and live CRM readback](https://drive.google.com/file/d/1COzcc3ILc3NvyRU5jFDZkBsH1dT_Jb_Q/view?usp=sharing)

## Bellhaven reconciliation methodology

## Establishing the roster

The paginated directory listed 34 communities. The homepage independently reported 35 and linked to Bellhaven Meadows of Findlay, which was not yet in the directory. Combining those sources yielded 35 distinct community pages. The discovery process validates pagination and coverage before proposing any action, then records each site’s displayed name, physical address, care offerings and source URL. The baseline CRM snapshot contained 121 accounts.

## Matching sites to accounts

The matcher normalizes case, punctuation, franchise prefixes, and common street forms such as Northwest/NW and Street/St. It weighs street (5), name (4), ZIP (3), and city (2); a score alone does not establish identity. It requires corroboration across address and geography, or across name, city and state with a confirmed ZIP or street. A P.O. box is not used as a physical facility address. A consistent set of geography fields distinguishes same-name facilities in different states.

The unique Bellhaven parent is identified from the CRM’s parent account, not by matching every account whose name contains “Bellhaven.” Source care labels are kept in evidence and mapped to CRM terms: “Short-Term Rehabilitation & Nursing” to “Skilled Nursing,” and “Memory Support” to “Memory Care.” Only genuinely different or additional care categories generate changes.

| Case | Dry-run decision |
| --- | --- |
| Portsmouth | Correct only the ZIP: the name, street, city and state corroborate the account. |
| Chesterton | Rename the existing account. The street forms are equivalent, and the geography matches. |
| Amberly Manor (Hudson, OH), Union Square, Batavia and Carlisle | Propose four new accounts. The Colorado Amberly Manor is a separate facility, not a record to move. |
| Owosso | Propose marking the zero-history twin inactive and linking it as a duplicate. The other record uniquely matches the website’s displayed details. |
| Alliance, Coldwater and Sandusky | Flag as **Needs Review** and append a roster-absence note. Do not close or detach the accounts, or alter billing and balances. |
| Kettering | Leave for review: three records at the same address do not establish which one is current. |
| Monroe, Erie and Port Clinton | Keep the matched Bellhaven records; hold the co-located accounts under other groups for review. A shared address does not prove duplicate ownership. Targeted public-administrator checks corroborated the existing Bellhaven accounts for Erie and Port Clinton, not the cross-group records. |
| Marietta and Tiffin | Propose change-of-ownership (CHOW) workflows. Create a current account under Bellhaven; preserve the original ownership, account history and balances, and update the original only to link to the new account. |

## Safety and reruns

Discovery proposes actions without writing to the CRM. It retains the original CRM values and the public evidence so a reviewer can see why each change was proposed. Write proposals include original values to detect stale data. A move with missing or inconsistent financial evidence is held for review. Existing successor links prevent a repeat CHOW, and an already-added roster-absence note is not appended again.

The baseline dry run proposed **16 updates, 4 creates, 2 CHOW workflows and 1 duplicate action**. It also found **5 review-only items and 15 no-ops**. These are proposal counts, not a record of changes applied. A website roster can establish what Bellhaven publishes; it does not by itself establish a facility closure or ownership of a co-located account.

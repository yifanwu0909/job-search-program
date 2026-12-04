#!/usr/bin/env python3
"""Invitation-tracking tests (the user, Nov 10, 2026 — invitations in code).

ISOLATED BY CONSTRUCTION: every file this suite touches is a fresh
temp event book under tempfile.mkdtemp. Nothing here reads or writes
the live program/events.jsonl or the live outreach log — the Nov 7,
2026 incident rule (a test briefly deleted the LIVE friction flag) is
why this suite never resolves a live path: the book path is built
from the temp dir only, and the suite asserts that before writing.

Covered: record validation (refusals write nothing), the duplicate
person+date guard, daily / all-time counting across the REAL
backfilled history (420 through Nov 10, 2026 — the same numbers
backfill_invitations.py seeded into the live book), quota math
vs the 30/day target, backfill idempotence, counter snapshots with
the within-day discrepancy flag (the Nov 10 flake: counter delta 29
vs 30 recorded -> discrepancy -1) and cross-day drift (start 1,174
after a prior end of 1,178 -> drift -4), and the architectural
guarantee that the application fold (state.fold_events) cannot see
invitation events.

Run: python3 tests/run_invitation_tests.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "engine"))
sys.path.insert(0, str(BASE / "checks"))

import events as events_mod  # noqa: E402
import invitations as inv  # noqa: E402
import outreach_targets as ot  # noqa: E402
import state as state_mod  # noqa: E402

FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


# The verified pre-code history (the Nov 10 outreach run's own
# accounting in the prose log; all-time 420 through Nov 10, 2026).
HISTORY = [
    {"date": "2026-10-30", "count": 100},
    {"date": "2026-10-31", "count": 30},
    {"date": "2026-11-01", "count": 30},
    {"date": "2026-11-02", "count": 30},
    {"date": "2026-11-03", "count": 30},
    {"date": "2026-11-04", "count": 30},
    {"date": "2026-11-05", "count": 30},
    {"date": "2026-11-06", "count": 30},
    {"date": "2026-11-07", "count": 30},
    {"date": "2026-11-08", "count": 20},
    {"date": "2026-11-09", "count": 30},
    {"date": "2026-11-10", "count": 30},
]
TS = "2026-11-11T10:30:00-06:00"  # a live-style send on Nov 11 CT


def _book(tmp: Path) -> Path:
    book = tmp / "events.jsonl"
    assert BASE not in book.parents or "tmp" in str(book), book
    return book


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="invite-tests-"))
    book = _book(tmp)
    live = BASE / "events.jsonl"
    check("t0 book is a temp file, never the live book", book != live)

    # --- validation: refusals write nothing -------------------------
    for bad, label in [
            ({"note": True}, "missing person"),
            ({"person": "  ", "note": True}, "blank person"),
            ({"person": "Ada Lovelace"}, "missing note flag"),
            ({"person": "Ada Lovelace", "note": "yes"},
             "note flag not a bool"),
            ({"person": "Ada Lovelace", "note": True,
              "ts": "not-a-date"}, "unparseable ts")]:
        res = inv.record_invites(book, bad)
        check(f"v: {label} refused, nothing recorded",
              res["recorded"] == [] and len(res["refused"]) == 1)
    check("v: refused packets left the book absent/empty",
          not book.exists() or book.read_text() == "")

    # --- record + daily counting + quota ----------------------------
    res = inv.record_invites(book, {"invites": [
        {"person": "Ada Lovelace", "note": True, "source": "contacto",
         "company": "Analytical Engines", "role": "Recruiter", "ts": TS},
        {"person": "Grace Hopper", "note": False, "source": "contacto",
         "ts": TS},
        {"person": "Alan Turing", "note": True, "source": "contacto",
         "ts": TS}]})
    check("r: batch of 3 recorded", len(res["recorded"]) == 3
          and res["refused"] == [])
    st = inv.compute_status(book, date="2026-11-11")
    check("r: daily count 3", st["sent_on_date"] == 3)
    check("r: all-time 3", st["all_time"] == 3)
    check("r: quota remaining 27 of 30", st["remaining_today"] == 27
          and st["target"] == 30)

    # --- duplicate guard ---------------------------------------------
    res = inv.record_invites(book, {"person": "ada  lovelace",
                                    "note": True, "source": "contacto",
                                    "ts": TS})
    check("d: same person+date (case/space variant) refused",
          res["recorded"] == [] and len(res["refused"]) == 1
          and "duplicate" in res["refused"][0]["error"])
    res = inv.record_invites(book, {
        "person": "Ada Lovelace", "note": True, "source": "contacto",
        "ts": "2026-11-12T09:00:00-06:00"})
    check("d: same person on a DIFFERENT date records fine",
          len(res["recorded"]) == 1)
    st = inv.compute_status(book, date="2026-11-11")
    check("d: daily count unchanged by the refused duplicate",
          st["sent_on_date"] == 3)

    # --- contacto-only source gate on recording (the user, Nov 14, 2026) ---
    res = inv.record_invites(book, {"person": "No Source",
                                    "note": True, "ts": TS})
    check("s: send with NO source refused, nothing recorded",
          res["recorded"] == [] and len(res["refused"]) == 1
          and "source" in res["refused"][0]["error"])
    res = inv.record_invites(book, {"person": "Network Person",
                                    "note": True, "ts": TS,
                                    "source": "my_network"})
    check("s: send sourced from My Network refused (contacto only)",
          res["recorded"] == [] and len(res["refused"]) == 1
          and "not contacto" in res["refused"][0]["error"])
    st = inv.compute_status(book, date="2026-11-11")
    check("s: daily count still 3 after the source refusals",
          st["sent_on_date"] == 3)

    # --- counter snapshots: the Nov 10 flake, as numbers -------------
    inv.record_counter(book, "start", 100, day="2026-11-11", ts=TS)
    inv.record_counter(book, "end", 103, day="2026-11-11", ts=TS)
    st = inv.compute_status(book, date="2026-11-11")
    check("c: clean day reconciles (delta 3 == recorded 3)",
          st["counter"]["counter_delta"] == 3
          and st["counter"]["discrepancy"] == 0
          and st["counter"]["reconciled"] is True)
    try:
        inv.record_counter(book, "start", 101, day="2026-11-11", ts=TS)
        dup_snap = False
    except ValueError:
        dup_snap = True
    check("c: second start snapshot for a day refused", dup_snap)
    try:
        inv.record_counter(book, "middle", 101, day="2026-11-11", ts=TS)
        bad_phase = False
    except ValueError:
        bad_phase = True
    check("c: bad phase refused", bad_phase)

    # --- backfill: the real history, in a SECOND temp book -----------
    tmp2 = Path(tempfile.mkdtemp(prefix="invite-tests-bf-"))
    book2 = _book(tmp2)
    res = inv.record_backfill(book2, HISTORY, counters=[
        {"date": "2026-11-09", "phase": "end", "counter": 1178},
        {"date": "2026-11-10", "phase": "start", "counter": 1174},
        {"date": "2026-11-10", "phase": "end", "counter": 1203}])
    check("b: 12 days + 3 counters appended",
          len(res["appended"]) == 12
          and len(res["counters_appended"]) == 3)
    st = inv.compute_status(book2, date="2026-11-10")
    check("b: all-time == 420", st["all_time"] == 420,
          f"got {st['all_time']}")
    for row in HISTORY:
        got = st["by_day"][row["date"]]["total"]
        check(f"b: {row['date']} == {row['count']}", got == row["count"],
              f"got {got}")
    check("b: Nov 10 quota remaining 0 (30 of 30)",
          inv.compute_status(book2, date="2026-11-10")
          ["remaining_today"] == 0)
    check("b: Nov 8 quota remaining 10 (20 of 30)",
          inv.compute_status(book2, date="2026-11-08")
          ["remaining_today"] == 10)
    c = st["counter"]
    check("b: Nov 10 counter delta 29 vs recorded 30 -> discrepancy -1",
          c["counter_delta"] == 29 and c["discrepancy"] == -1
          and c["reconciled"] is False)
    check("b: cross-day drift -4 (start 1174 vs prior end 1178)",
          c["drift_from_prior_end"] == -4 and c["prior_end"] == 1178)
    res2 = inv.record_backfill(book2, HISTORY)
    check("b: re-running the backfill is idempotent (all skipped)",
          len(res2["appended"]) == 0 and len(res2["skipped"]) == 12)
    check("b: all-time still 420 after the idempotent re-run",
          inv.compute_status(book2)["all_time"] == 420)

    # backfill + individual sends share one count
    inv.record_invites(book2, {"person": "Synthetic Person",
                               "note": True, "source": "contacto",
                               "ts": "2026-11-08T11:00:00-06:00"})
    st8 = inv.compute_status(book2, date="2026-11-08")
    check("b: Nov 8 total 21 after one live-style send "
          "(20 backfilled + 1)", st8["sent_on_date"] == 21
          and st8["remaining_today"] == 9)

    # --- the application fold cannot see invitation events -----------
    folded = state_mod.fold_events(events_mod.read_events(book2))
    check("f: fold_events yields no verified items from invites",
          folded["verified"] == set() and folded["items"] == {})

    # --- outreach targets: code dictates, agent does not judge -------
    # (the user, Nov 13, 2026: contacto returns a JSON packet; code decides
    # yes/no per person from rules.yaml invitations.hiring_contacts —
    # NO per-role cap, NO peers.)
    import yaml as _yaml
    _rules = _yaml.safe_load(
        (BASE / "config" / "rules.yaml").read_text(encoding="utf-8"))
    _hc = (_rules.get("invitations") or {}).get("hiring_contacts") or {}
    check("t: config carries hiring_contacts with max_per_role null "
          "(no cap, the user Nov 13 2026)",
          _hc.get("max_per_role", "missing") is None
          and "allow_title_keywords" in _hc)

    def _t(person, title, company="Acme", typ="influencer",
           link="https://www.linkedin.com/in/x", cur=True,
           source="contacto"):
        t = {"person": person, "title": title, "company": company,
             "type": typ, "link": link, "current_employee": cur,
             "role": "Data Scientist"}
        if source is not None:
            t["source"] = source
        return t

    _blocked = {state_mod.normalize_company("Cognizant")}
    _out = ot.validate_targets({"targets": [
        _t("Rita", "Senior Technical Recruiter", typ="recruiter"),
        _t("Hank", "Director of Data Science", typ="hiring_manager"),
        _t("Vera", "VP, Machine Learning", typ="hiring_manager"),
        _t("Stan", "Staff Data Scientist"),
        _t("Priya", "Principal Machine Learning Engineer"),
        _t("Lena", "Data Science Lead"),
        _t("Mona", "Data Science Manager", typ="hiring_manager"),
        _t("Pete", "Senior Data Scientist"),
        _t("June", "Junior Data Scientist"),
        _t("Dana", "Data Scientist"),
        _t("Mike", "Senior Machine Learning Engineer"),
        _t("Paul", "Data Scientist", typ="peer"),
        _t("Bree", "Director of Data Science", company="Cognizant",
           typ="hiring_manager"),
        _t("Former", "Principal Data Scientist", cur=False),
        _t("Nolink", "Director of Data Science", link="",
           typ="hiring_manager"),
        _t("Nosrc", "Director of Data Science", source=None,
           typ="hiring_manager"),
        _t("Linky", "Director of Data Science", source="linkedin_search",
           typ="hiring_manager"),
    ]}, _hc, _blocked)
    _acc = {r["person"] for r in _out["accepted"]}
    _rej = {r["person"]: r["reason"] for r in _out["rejected"]}
    check("t: recruiter/hiring-manager/VP/staff/principal/lead/manager "
          "all accepted", _acc == {"Rita", "Hank", "Vera", "Stan",
                                   "Priya", "Lena", "Mona"},
          f"accepted={sorted(_acc)}")
    check("t: SEVEN accepted for ONE role — no per-role cap in code",
          len(_out["accepted"]) == 7)
    check("t: senior/junior/plain DS and senior MLE rejected as peers",
          all(_rej.get(p) == "peer_or_below_no_influence_title"
              for p in ("Pete", "June", "Dana", "Mike")))
    check("t: finder-labelled peer rejected even with a DS title",
          _rej.get("Paul") == "peer_type_labelled_by_finder")
    check("t: blocked company rejected",
          _rej.get("Bree") == "blocked_company")
    check("t: unverified current employment rejected",
          _rej.get("Former") == "current_employment_not_verified")
    check("t: missing profile link rejected",
          _rej.get("Nolink") == "not_a_linkedin_profile_link")
    check("t: config carries contacto_only (the user, Nov 14 2026; "
          "the Dec 4 2026 fallback is the one named exception)",
          _hc.get("contacto_only") is True
          and _hc.get("linkedin_search_for_outreach")
          == "never_except_linkedin_search_fallback_after_exhaustion")
    check("t: target with NO source label rejected (contacto only)",
          _rej.get("Nosrc") == "source_missing_contacto_only")
    check("t: target labelled LinkedIn search rejected (contacto only)",
          _rej.get("Linky") == "non_contacto_source_refused")
    # --- replenishment targets (the user, Nov 23, 2026; US-wide
    # Nov 24, 2026) ---------------------------------------------------
    # Still contacto-only: the run replenishes a dry pool by running
    # contacto on US AI/ML/Data postings; code accepts only US-based
    # AI/ML/data recruiter titles flagged replenishment.
    def _r(person, title, location="San Francisco, California"):
        t = _t(person, title, typ="recruiter", source="contacto")
        t["location"] = location
        t["replenishment"] = True
        return t
    _out = ot.validate_targets({"targets": [
        _r("Cal", "AI Technical Recruiter"),
        _r("Nyc", "Technical Recruiter", location="New York, New York"),
        _r("Lon", "Technical Recruiter",
           location="London, England, United Kingdom"),
        _r("Dir", "Director of Data Science"),
        _r("Gen", "Recruiter"),
    ]}, _hc, _blocked)
    _acc = {r["person"] for r in _out["accepted"]}
    _rej = {r["person"]: r["reason"] for r in _out["rejected"]}
    check("t: US AI technical recruiters accepted as replenishment",
          _acc == {"Cal", "Nyc"}, f"accepted={sorted(_acc)} rejected={_rej}")
    check("t: replenishment outside the US refused",
          _rej.get("Lon") == "replenishment_location_not_us")
    check("t: replenishment non-recruiter title refused",
          _rej.get("Dir") == "replenishment_not_recruiter_title")
    check("t: replenishment recruiter without AI/ML/data keyword refused",
          _rej.get("Gen") == "replenishment_title_not_ai_ml_data")
    check("t: config carries the replenishment block (Nov 23 2026)",
          ((_hc.get("replenishment_when_pool_exhausted") or {})
           .get("enabled")) is True)
    # --- replenishment location forms (fix, Nov 27, 2026) -------------
    # LinkedIn locations rarely spell the state out: ", ST" abbreviations
    # and bare city / metro names must pass the US gate, while non-US
    # places still refuse. (Nov 25, 2026: a whole packet refused on
    # city-only locations; Nov 27, 2026: replenishment produced 0
    # code-ready targets and the day closed at 5 of 30.)
    _out2 = ot.validate_targets({"targets": [
        _r("Abbr", "AI Technical Recruiter", location="San Jose, CA"),
        _r("AbbrTx", "Technical Recruiter, AI", location="Austin, TX"),
        _r("City", "ML Technical Recruiter", location="Austin"),
        _r("Metro", "Data Technical Recruiter",
           location="Greater Seattle Area"),
        _r("MetroLa", "AI Recruiter", location="Los Angeles Metropolitan Area"),
        _r("Tor", "AI Technical Recruiter",
           location="Toronto, Ontario, Canada"),
        _r("Van", "AI Technical Recruiter",
           location="Vancouver, British Columbia, Canada"),
    ]}, _hc, _blocked)
    _acc2 = {r["person"] for r in _out2["accepted"]}
    _rej2 = {r["person"]: r["reason"] for r in _out2["rejected"]}
    check("t: replenishment accepts ', ST' and city/metro US locations",
          _acc2 == {"Abbr", "AbbrTx", "City", "Metro", "MetroLa"},
          f"accepted={sorted(_acc2)} rejected={_rej2}")
    check("t: replenishment still refuses non-US locations",
          _rej2.get("Tor") == "replenishment_location_not_us"
          and _rej2.get("Van") == "replenishment_location_not_us",
          f"rejected={_rej2}")
    try:
        ot.validate_targets({"nope": []}, _hc, _blocked)
        check("t: malformed packet refused whole", False)
    except ValueError:
        check("t: malformed packet refused whole", True)

    # --- pool-first (the user, Nov 30, 2026) --------------------------
    # The Nov 30, 2026 failure, replayed against code: 11 of 39
    # accepted targets were people already invited on earlier days,
    # discovered only at profile time after finding stopped; the day
    # closed 23 of 30. Code now (a) refuses book-known people at
    # targets time, (b) holds the accepted pool as a code record,
    # (c) demands POOL_READY (remaining x 1.5) before sending, and
    # (d) grants EXHAUSTED only on recorded dry rounds.
    _tmp3 = Path(tempfile.mkdtemp(prefix="inv_pool_"))
    book3 = _tmp3 / "events.jsonl"
    assert BASE not in book3.parents  # never a live path
    inv.record_invites(book3, {"person": "Old Pending", "note": True,
                               "source": "contacto",
                               "ts": "2026-11-29T12:00:00-06:00"})
    _excl = inv.exclude_map(book3, "2026-11-30")
    _out3 = ot.validate_targets({"targets": [
        _t("Old Pending", "Senior Technical Recruiter", typ="recruiter"),
        _t("New Person", "Senior Technical Recruiter", typ="recruiter"),
        _t("New Person", "Senior Technical Recruiter", typ="recruiter"),
    ]}, _hc, _blocked, exclude=_excl)
    _acc3 = {r["person"] for r in _out3["accepted"]}
    _rej3 = {r["person"]: r["reason"] for r in _out3["rejected"]}
    check("p: person invited on an earlier day refused at targets time",
          _rej3.get("Old Pending") == "already_invited_recorded")
    check("p: same person twice in one packet refused the second time",
          _acc3 == {"New Person"}
          and list(_rej3.values()).count("duplicate_in_same_packet") == 1,
          f"accepted={sorted(_acc3)} rejected={_rej3}")

    def _pool_rows(n, start=0):
        return [{"person": f"Pool Person {i:02d}",
                 "source": "contacto", "company": "Acme",
                 "role": "Data Scientist"}
                for i in range(start, start + n)]

    _r1 = inv.record_accepted(book3, _pool_rows(20), "2026-11-30",
                              round_no=1)
    check("p: accepted targets recorded into the day's pool",
          len(_r1["recorded"]) == 20)
    _r1b = inv.record_accepted(book3, _pool_rows(20), "2026-11-30",
                               round_no=1)
    check("p: re-recording the same pool is idempotent",
          len(_r1b["recorded"]) == 0 and len(_r1b["skipped"]) == 20)
    inv.record_finding_round(book3, {"round": 1, "postings": 8,
                                     "candidates": 26, "region": "ca"},
                             day="2026-11-30")
    _pool = inv.compute_pool(book3, date="2026-11-30", target=30)
    check("p: pool of 20 vs need 45 (30 x 1.5 buffer) is POOL_SHORT",
          _pool["verdict"] == "POOL_SHORT"
          and _pool["pool_available"] == 20
          and _pool["pool_needed"] == 45, f"pool={_pool}")
    inv.record_accepted(book3, _pool_rows(25, start=20), "2026-11-30",
                        round_no=2)
    inv.record_finding_round(book3, {"round": 2, "postings": 9,
                                     "candidates": 22, "region": "us"},
                             day="2026-11-30")
    _pool = inv.compute_pool(book3, date="2026-11-30", target=30)
    check("p: pool of 45 covering the buffered need is POOL_READY",
          _pool["verdict"] == "POOL_READY"
          and _pool["pool_available"] == 45, f"pool={_pool}")
    # Verification burns 16 (the Nov 30 fallout): pool drops below the
    # need with quota unmet -> back to POOL_SHORT, never "exhausted".
    _sk = inv.record_skips(book3, {"skips": [
        {"person": f"Pool Person {i:02d}", "reason": "already_pending"}
        for i in range(16)]}, day="2026-11-30")
    check("p: profile-verification skips recorded against the pool",
          len(_sk["recorded"]) == 16 and not _sk["refused"])
    _sk2 = inv.record_skips(book3, {"skips": [
        {"person": "Pool Person 00", "reason": "already_pending"}]},
        day="2026-11-30")
    check("p: a repeat skip for the same person+day is refused",
          len(_sk2["refused"]) == 1)
    _pool = inv.compute_pool(book3, date="2026-11-30", target=30)
    check("p: after fallout the verdict is POOL_SHORT (keep finding)",
          _pool["verdict"] == "POOL_SHORT"
          and _pool["pool_available"] == 29, f"pool={_pool}")
    try:
        inv.record_finding_round(book3, {"round": 2, "postings": 1,
                                         "candidates": 1, "region": "us"},
                                 day="2026-11-30")
        check("p: a finding round cannot be recorded twice", False)
    except ValueError:
        check("p: a finding round cannot be recorded twice", True)
    # Exhaustion is a code verdict: >= 4 rounds AND the last 2 dry.
    inv.record_finding_round(book3, {"round": 3, "postings": 6,
                                     "candidates": 3, "region": "us"},
                             day="2026-11-30")
    _pool = inv.compute_pool(book3, date="2026-11-30", target=30)
    check("p: 3 rounds with 1 dry trailing round is NOT exhausted",
          _pool["verdict"] == "POOL_SHORT", f"pool={_pool}")
    inv.record_finding_round(book3, {"round": 4, "postings": 6,
                                     "candidates": 2, "region": "us"},
                             day="2026-11-30")
    _pool = inv.compute_pool(book3, date="2026-11-30", target=30)
    check("p: 4 rounds with the last 2 dry is EXHAUSTED",
          _pool["verdict"] == "EXHAUSTED"
          and _pool["dry_trailing_rounds"] == 2, f"pool={_pool}")
    # Quota met beats everything.
    for i in range(30):
        inv.record_invites(book3, {"person": f"Sent Person {i:02d}",
                                   "note": True, "source": "contacto",
                                   "ts": "2026-11-30T13:00:00-06:00"})
    _pool = inv.compute_pool(book3, date="2026-11-30", target=30)
    check("p: 30 sent is QUOTA_MET regardless of the pool",
          _pool["verdict"] == "QUOTA_MET", f"pool={_pool}")
    # The pool events must stay invisible to the application fold.
    folded3 = state_mod.fold_events(events_mod.read_events(book3))
    check("p: fold_events cannot see pool events either",
          folded3["verified"] == set() and folded3["items"] == {})

    # --- send-identity guard (the user, Dec 3, 2026) ------------------
    # The Nov 21, 2026 mistake, replayed against code with synthetic
    # names: the run meant to invite the code-accepted target "Rick
    # Intended", but a Connect control in a profile sidebar belonged
    # to "Rick Sidebar" and a bare invitation went to him — not a
    # contacto target, never code-accepted, never recorded; only the
    # counter reconciliation exposed it. Code now gates the click
    # (check_send_clearance) and the record (record_invites with
    # send_identity_guard=True): a send may only start on the
    # target's own profile page, the displayed name must match the
    # target exactly, the page slug must match the contacto link code
    # accepted, the Sent-view recipient must be the target, and a
    # note must be attached — anything else is refused, never counted.
    _tmp4 = Path(tempfile.mkdtemp(prefix="inv_guard_"))
    book4 = _tmp4 / "events.jsonl"
    assert BASE not in book4.parents  # never a live path
    GTS = "2026-12-03T11:00:00-06:00"
    GDAY = "2026-12-03"
    inv.record_accepted(book4, [
        {"person": "Rick Intended", "source": "contacto",
         "company": "Acme", "role": "Data Scientist",
         "link": "https://www.linkedin.com/in/rick-intended"}],
        GDAY, round_no=1)
    _pool_rows = [e for e in inv.invite_events(book4)
                  if e.get("type") == "invite_target_accepted"]
    check("g: accepted pool row stores the contacto link",
          len(_pool_rows) == 1
          and _pool_rows[0].get("link")
          == "https://www.linkedin.com/in/rick-intended")

    def _clear(person="Rick Intended", name="Rick Intended",
               url="https://www.linkedin.com/in/rick-intended",
               surface="profile_page"):
        return inv.check_send_clearance(book4, {
            "person": person, "profile_name": name,
            "profile_url": url, "surface": surface}, day=GDAY)

    _c = _clear()
    check("g: clearance CLEARED on the target's own profile page",
          _c["verdict"] == "CLEARED" and _c["reasons"] == [],
          f"clearance={_c}")
    _c = _clear(surface="sidebar")
    check("g: clearance REFUSED from a sidebar surface",
          _c["verdict"] == "REFUSED"
          and any("send_surface_not_profile_page" in r
                  for r in _c["reasons"]), f"clearance={_c}")
    _c = _clear(surface="search_results",
                url="https://www.linkedin.com/search/results/people/"
                    "?keywords=Rick")
    check("g: clearance REFUSED from a search-results surface",
          _c["verdict"] == "REFUSED"
          and any("send_surface_not_profile_page" in r
                  for r in _c["reasons"]), f"clearance={_c}")
    _c = _clear(name="Rick Sidebar",
                url="https://www.linkedin.com/in/rick-sidebar")
    check("g: clearance REFUSED when the page is a different person "
          "(the Nov 21 sidebar man)",
          _c["verdict"] == "REFUSED"
          and any("profile_name_mismatch" in r for r in _c["reasons"])
          and any("profile_url_not_target_profile" in r
                  for r in _c["reasons"]), f"clearance={_c}")
    _c = _clear(url="https://www.linkedin.com/in/rick-sidebar")
    check("g: clearance REFUSED on URL slug alone (name right, "
          "page wrong)",
          _c["verdict"] == "REFUSED"
          and any("profile_url_not_target_profile" in r
                  for r in _c["reasons"]), f"clearance={_c}")
    _c = _clear(person="Never Accepted", name="Never Accepted",
                url="https://www.linkedin.com/in/never-accepted")
    check("g: clearance REFUSED for a person code never accepted",
          _c["verdict"] == "REFUSED"
          and any("target_not_code_accepted" in r
                  for r in _c["reasons"]), f"clearance={_c}")

    def _send(**kw):
        pkt = {"person": "Rick Intended", "note": True,
               "source": "contacto", "ts": GTS,
               "profile_name": "Rick Intended",
               "profile_url":
                   "https://www.linkedin.com/in/rick-intended/",
               "surface": "profile_page", "sent_to": "Rick Intended"}
        pkt.update(kw)
        return inv.record_invites(book4, pkt, send_identity_guard=True)

    _r = _send()
    check("g: guarded record accepts a fully matching send",
          len(_r["recorded"]) == 1 and _r["refused"] == [])
    check("g: the recorded event carries the identity evidence",
          _r["recorded"][0].get("sent_to") == "Rick Intended"
          and "rick-intended" in (_r["recorded"][0]
                                  .get("profile_url") or ""))
    check("g: guarded daily count is 1",
          inv.compute_status(book4, date=GDAY)["sent_on_date"] == 1)
    # The Nov 21 replay: the send is claimed for the target but the
    # Sent view shows it actually went to the sidebar man.
    _r = _send(sent_to="Rick Sidebar", ts="2026-12-03T11:05:00-06:00")
    check("g: record REFUSED when the Sent view names a different "
          "recipient (the sidebar-send replay)",
          _r["recorded"] == [] and len(_r["refused"]) == 1
          and "recipient_mismatch" in _r["refused"][0]["error"],
          f"refused={_r['refused']}")
    # A send recorded FOR the sidebar man himself: never accepted.
    _r = inv.record_invites(book4, {
        "person": "Rick Sidebar", "note": True, "source": "contacto",
        "ts": "2026-12-03T11:06:00-06:00",
        "profile_name": "Rick Sidebar",
        "profile_url": "https://www.linkedin.com/in/rick-sidebar",
        "surface": "profile_page", "sent_to": "Rick Sidebar"},
        send_identity_guard=True)
    check("g: record REFUSED for a recipient code never accepted",
          _r["recorded"] == [] and len(_r["refused"]) == 1
          and "target_not_code_accepted" in _r["refused"][0]["error"])
    _r = _send(surface="sidebar", ts="2026-12-03T11:07:00-06:00")
    check("g: record REFUSED for a sidebar-surface send",
          _r["recorded"] == []
          and "send_surface_not_profile_page"
          in _r["refused"][0]["error"])
    _r = _send(note=False, ts="2026-12-03T11:08:00-06:00")
    check("g: record REFUSED for a bare (note-less) send",
          _r["recorded"] == []
          and "bare_invitation_no_note" in _r["refused"][0]["error"])
    _r = _send(profile_name="Rick Sidebar",
               ts="2026-12-03T11:09:00-06:00")
    check("g: record REFUSED when the profile name mismatches",
          _r["recorded"] == []
          and "profile_name_mismatch" in _r["refused"][0]["error"])
    check("g: refused sends never moved the count (still 1)",
          inv.compute_status(book4, date=GDAY)["sent_on_date"] == 1)
    # Back-compat: without the guard flag the legacy packet shape
    # still records (direct engine callers / one-off tools); spine.py
    # is what enforces the guard for the outreach run.
    _r = inv.record_invites(book4, {"person": "Legacy Person",
                                    "note": True, "source": "contacto",
                                    "ts": "2026-12-03T12:00:00-06:00"})
    check("g: unguarded legacy record still works (guard enforced "
          "by spine.py, opt-in at the engine)",
          len(_r["recorded"]) == 1)

    # --- failed rounds + the US replenishment floor (Dec 3, 2026) -----
    # The Dec 3, 2026 close, replayed: 4 rounds (1 applied + 2 CA +
    # only 1 US-wide) in which contacto NAMED people but returned no
    # usable profile URL for anyone burned the day to EXHAUSTED at
    # 0 of 30. Now: (a) a no-URL round is FAILED — excluded from the
    # exhaustion arithmetic entirely, retried against fresh
    # postings; (b) EXHAUSTED also requires the healthy-round floor
    # AND at least min_us_rounds_before_exhaustion healthy US
    # rounds, so the US-wide supply (Wu, Nov 24, 2026: contacto can
    # never be run out — CA first, then the whole US) is genuinely
    # worked before a day may close short.
    _tmp5 = Path(tempfile.mkdtemp(prefix="inv_exhaust_"))
    book5 = _tmp5 / "events.jsonl"
    assert BASE not in book5.parents  # never a live path
    XDAY = "2026-12-03"
    _ev = None
    for _n, _region in ((1, "applied"), (2, "ca"), (3, "ca"),
                        (4, "us")):
        _ev = inv.record_finding_round(book5, {
            "round": _n, "postings": 4, "candidates": 6,
            "with_urls": 0, "region": _region}, day=XDAY)
    check("x: round record stores with_urls", _ev.get("with_urls") == 0)
    _pool = inv.compute_pool(book5, date=XDAY, target=30)
    check("x: 4 no-URL rounds are FAILED, not dry — no EXHAUSTED",
          _pool["verdict"] == "POOL_SHORT"
          and _pool["failed_rounds"] == 4
          and _pool["healthy_rounds"] == 0
          and _pool["dry_trailing_rounds"] == 0, f"pool={_pool}")
    # Healthy but dry rounds: URLs existed, code accepted nobody.
    for _n, _region in ((5, "ca"), (6, "ca"), (7, "us"), (8, "us")):
        inv.record_finding_round(book5, {
            "round": _n, "postings": 4, "candidates": 5,
            "with_urls": 3, "region": _region}, day=XDAY)
    _pool = inv.compute_pool(book5, date=XDAY, target=30)
    check("x: healthy dry rounds count, but the US floor (3) still "
          "blocks EXHAUSTED at 2 US rounds",
          _pool["verdict"] == "POOL_SHORT"
          and _pool["healthy_rounds"] == 4
          and _pool["us_rounds"] == 2
          and _pool["dry_trailing_rounds"] == 4, f"pool={_pool}")
    inv.record_finding_round(book5, {
        "round": 9, "postings": 4, "candidates": 5, "with_urls": 2,
        "region": "us"}, day=XDAY)
    _pool = inv.compute_pool(book5, date=XDAY, target=30)
    check("x: EXHAUSTED only once the US floor is met (3 healthy "
          "US rounds, floors cleared)",
          _pool["verdict"] == "EXHAUSTED"
          and _pool["us_rounds"] == 3
          and _pool["healthy_rounds"] == 5
          and _pool["failed_rounds"] == 4, f"pool={_pool}")
    # A legacy round (no with_urls recorded) stays healthy — the
    # failure verdict needs the recorded evidence, never a guess.
    _tmp6 = Path(tempfile.mkdtemp(prefix="inv_exhaust_legacy_"))
    book6 = _tmp6 / "events.jsonl"
    assert BASE not in book6.parents  # never a live path
    inv.record_finding_round(book6, {"round": 1, "postings": 3,
                                     "candidates": 7, "region": "us"},
                             day=XDAY)
    _pool = inv.compute_pool(book6, date=XDAY, target=30)
    check("x: a round recorded without with_urls stays healthy "
          "(no retroactive failure)",
          _pool["healthy_rounds"] == 1 and _pool["failed_rounds"] == 0)
    # The live config carries the raised floors (Wu, Dec 3, 2026).
    _pf = (_rules.get("invitations") or {}).get("pool_first") or {}
    check("x: rules.yaml pool_first carries the raised floors "
          "(8 healthy rounds, 3 US rounds)",
          _pf.get("min_finding_rounds_before_exhaustion") == 8
          and _pf.get("min_us_rounds_before_exhaustion") == 3,
          f"pool_first={_pf}")

    # --- linkedin_search fallback (the user, Dec 4, 2026) -------------
    # Wu's ONE scoped exception to contacto-only: "if contacto
    # exhausted, do the good old linkedin people search on AI
    # technical recruiters." The gate is the pool verdict computed by
    # code from the recorded finding rounds (spine.py hands it to
    # validate_targets) — never a state the run asserts — plus the
    # fallback config block, plus the replenishment shape (AI
    # technical recruiter, US location). The record path re-checks:
    # a linkedin_search send counts only for a person code accepted
    # into the day's pool AS a linkedin_search target.
    _fb = (_rules.get("invitations") or {}).get(
        "linkedin_search_fallback") or {}
    check("l: config carries the linkedin_search_fallback block, "
          "enabled, AI technical recruiters only",
          _fb.get("enabled") is True
          and _fb.get("trigger") == "pool_exhausted"
          and _fb.get("scope") == "ai_technical_recruiters_only"
          and _fb.get("source_label") == "linkedin_search",
          f"fallback={_fb}")

    def _ls(person, title, location="San Francisco, California",
            replenishment=True):
        t = _t(person, title, typ="recruiter", source="linkedin_search")
        t["location"] = location
        if replenishment:
            t["replenishment"] = True
        return t

    # (a) refused while the pool is NOT exhausted — every non-final
    # verdict refuses, and so does a disabled/absent fallback block.
    for _verdict in ("POOL_SHORT", "POOL_READY", "QUOTA_MET", None):
        _out = ot.validate_targets(
            {"targets": [_ls("Early Bird", "AI Technical Recruiter")]},
            _hc, _blocked, fallback_cfg=_fb, pool_verdict=_verdict)
        check(f"l: linkedin_search target refused at verdict "
              f"{_verdict}", _out["accepted"] == []
              and _out["rejected"][0]["reason"]
              == "linkedin_search_pool_not_exhausted",
              f"out={_out}")
    _out = ot.validate_targets(
        {"targets": [_ls("Early Bird", "AI Technical Recruiter")]},
        _hc, _blocked, fallback_cfg={"enabled": False},
        pool_verdict="EXHAUSTED")
    check("l: fallback disabled refuses like any non-contacto source",
          _out["accepted"] == []
          and _out["rejected"][0]["reason"]
          == "non_contacto_source_refused", f"out={_out}")
    _out = ot.validate_targets(
        {"targets": [_ls("Early Bird", "AI Technical Recruiter")]},
        _hc, _blocked)
    check("l: no fallback args at all keeps the Nov 14 behaviour",
          _out["accepted"] == []
          and _out["rejected"][0]["reason"]
          == "non_contacto_source_refused", f"out={_out}")
    # (b) accepted after exhaustion — CA and US-wide alike (the
    # CA-first order is the run's; code enforces the US boundary).
    _out = ot.validate_targets({"targets": [
        _ls("Fay Fallback", "AI Technical Recruiter"),
        _ls("Uli Us", "ML Technical Recruiter", location="Austin, TX"),
    ]}, _hc, _blocked, fallback_cfg=_fb, pool_verdict="EXHAUSTED")
    check("l: US AI technical recruiters accepted after exhaustion",
          {r["person"] for r in _out["accepted"]}
          == {"Fay Fallback", "Uli Us"}, f"out={_out}")
    # (c) the replenishment shape still decides after exhaustion:
    # peers, non-recruiters, keyword-less recruiters, non-US
    # locations, and unflagged targets all refuse.
    _out = ot.validate_targets({"targets": [
        _ls("Peer Person", "Senior Data Scientist"),
        _ls("Dir Person", "Director of Data Science"),
        _ls("Gen Person", "Recruiter"),
        _ls("Lon Person", "AI Technical Recruiter",
            location="London, England, United Kingdom"),
        _ls("Unflagged", "AI Technical Recruiter", replenishment=False),
    ]}, _hc, _blocked, fallback_cfg=_fb, pool_verdict="EXHAUSTED")
    _rej = {r["person"]: r["reason"] for r in _out["rejected"]}
    check("l: fallback accepts nobody in the refusal packet",
          _out["accepted"] == [], f"out={_out}")
    check("l: peer title refused even after exhaustion",
          _rej.get("Peer Person") == "peer_or_below_no_influence_title",
          f"rejected={_rej}")
    check("l: non-recruiter title refused even after exhaustion",
          _rej.get("Dir Person") == "replenishment_not_recruiter_title",
          f"rejected={_rej}")
    check("l: recruiter without AI/ML/data keyword refused",
          _rej.get("Gen Person") == "replenishment_title_not_ai_ml_data",
          f"rejected={_rej}")
    check("l: non-US location refused even after exhaustion",
          _rej.get("Lon Person") == "replenishment_location_not_us",
          f"rejected={_rej}")
    check("l: linkedin_search target without the replenishment flag "
          "refused", _rej.get("Unflagged")
          == "linkedin_search_not_replenishment_target",
          f"rejected={_rej}")
    # (e) contacto flow unchanged with the fallback machinery present:
    # a contacto replenishment recruiter still validates on a
    # non-exhausted day, and a plain contacto target is untouched.
    _connie = _t("Connie Contacto", "AI Technical Recruiter",
                 typ="recruiter", source="contacto")
    _connie["location"] = "San Francisco, California"
    _connie["replenishment"] = True
    _out = ot.validate_targets({"targets": [
        _connie,
        _t("Rita", "Senior Technical Recruiter", typ="recruiter"),
    ]}, _hc, _blocked, fallback_cfg=_fb, pool_verdict="POOL_SHORT")
    check("l: contacto targets validate exactly as before",
          {r["person"] for r in _out["accepted"]}
          == {"Connie Contacto", "Rita"}, f"out={_out}")

    # (d) the full book path: drive a fresh book to a code-computed
    # EXHAUSTED under the LIVE pool floors, accept a fallback target
    # against that verdict, and record its guarded send.
    _tmp7 = Path(tempfile.mkdtemp(prefix="inv_fallback_"))
    book7 = _tmp7 / "events.jsonl"
    assert BASE not in book7.parents  # never a live path
    FDAY = "2026-12-04"
    FTS = "2026-12-04T12:00:00-06:00"
    _pfcfg = dict(inv.DEFAULT_POOL_CFG)
    for _k in _pfcfg:
        if _pf.get(_k) is not None:
            _pfcfg[_k] = _pf[_k]
    for _n, _region in ((1, "applied"), (2, "ca"), (3, "ca"),
                        (4, "us"), (5, "us"), (6, "us"), (7, "us"),
                        (8, "us")):
        inv.record_finding_round(book7, {
            "round": _n, "postings": 4, "candidates": 5,
            "with_urls": 3, "region": _region}, day=FDAY)
    _pool = inv.compute_pool(book7, date=FDAY, target=30,
                             pool_cfg=_pfcfg)
    check("l: the driven book computes EXHAUSTED under the live "
          "floors", _pool["verdict"] == "EXHAUSTED", f"pool={_pool}")
    _fay = _ls("Fay Fallback", "AI Technical Recruiter")
    _fay["link"] = "https://www.linkedin.com/in/fay-fallback"
    _out = ot.validate_targets({"targets": [_fay]}, _hc, _blocked,
                               fallback_cfg=_fb,
                               pool_verdict=_pool["verdict"])
    check("l: fallback target accepted against the computed verdict",
          len(_out["accepted"]) == 1, f"out={_out}")
    _acc = inv.record_accepted(book7, _out["accepted"], FDAY)
    check("l: fallback target recorded into the pool with its "
          "source", len(_acc["recorded"]) == 1
          and _acc["recorded"][0].get("source") == "linkedin_search",
          f"recorded={_acc}")
    _r = inv.record_invites(book7, {
        "person": "Fay Fallback", "note": True,
        "source": "linkedin_search", "ts": FTS,
        "profile_name": "Fay Fallback",
        "profile_url": "https://www.linkedin.com/in/fay-fallback/",
        "surface": "profile_page", "sent_to": "Fay Fallback"},
        send_identity_guard=True)
    check("l: guarded linkedin_search send records after exhaustion",
          len(_r["recorded"]) == 1 and _r["refused"] == []
          and _r["recorded"][0].get("source") == "linkedin_search",
          f"res={_r}")
    check("l: the fallback send counts toward the day",
          inv.compute_status(book7, date=FDAY)["sent_on_date"] == 1)
    # A linkedin_search send to a CONTACTO-accepted person refuses:
    # the label must match the acceptance path, not just the pool.
    inv.record_accepted(book7, [
        {"person": "Connie Contacto", "source": "contacto",
         "company": "Acme", "role": "Data Scientist",
         "link": "https://www.linkedin.com/in/connie-contacto"}],
        FDAY)
    _r = inv.record_invites(book7, {
        "person": "Connie Contacto", "note": True,
        "source": "linkedin_search", "ts": FTS,
        "profile_name": "Connie Contacto",
        "profile_url": "https://www.linkedin.com/in/connie-contacto",
        "surface": "profile_page", "sent_to": "Connie Contacto"},
        send_identity_guard=True)
    check("l: linkedin_search send refused for a contacto-accepted "
          "person", _r["recorded"] == [] and len(_r["refused"]) == 1
          and "LINKEDIN-SEARCH FALLBACK" in _r["refused"][0]["error"],
          f"res={_r}")
    _r = inv.record_invites(book7, {
        "person": "Never Accepted", "note": True,
        "source": "linkedin_search", "ts": FTS})
    check("l: linkedin_search send refused for a person code never "
          "accepted", _r["recorded"] == []
          and "LINKEDIN-SEARCH FALLBACK" in _r["refused"][0]["error"])
    check("l: refused fallback sends never moved the count (still 1)",
          inv.compute_status(book7, date=FDAY)["sent_on_date"] == 1)

    print(f"\n{'ALL PASS' if not FAILS else 'FAILURES: ' + ', '.join(FAILS)}"
          f" ({len(FAILS)} failed)")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())

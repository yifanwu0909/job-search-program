"""invitations.py — connection-invitation tracking in code.

the user, Nov 10, 2026: "handle the tracking in the code." Until now the
daily invitation count lived only in the prose outreach log and in
LinkedIn's own Sent-People counter — which is flaky (Nov 10, 2026: the
counter started the run at 1,174 although the Nov 9 run had ended at
1,178; the day's 30 sends were real, verified one by one in the Sent
list, and the discrepancy survived only as unexplained prose).

This module gives invitations the same discipline applications have:
  * the RUN judges (it saw the send verify as Pending) and hands code
    a small structured packet — never prose for code to parse;
  * code validates the packet and appends ONE event to the event book
    (events.append_invite_event; invite_sent / invite_backfill /
    invite_counter — no `item` key, so the application fold never
    sees them);
  * every count a report quotes — sent today, all-time total,
    remaining quota vs rules.yaml invitations.daily_target — is
    COMPUTED here from the book, never re-derived by a run;
  * the Sent-People counter is data, not truth: a run records its
    start and end readings as invite_counter snapshots, and
    compute_status exposes the arithmetic — within-day discrepancy
    (counter delta minus recorded sends) and cross-day drift (today's
    start reading minus the latest earlier end reading) — as numbers.

DUPLICATE GUARD (in the spirit of pipeline.record's, Nov 7, 2026): a
second invite_sent for the same normalized person name on the same CT
date is REFUSED before anything is written, as is a second counter
snapshot for the same day+phase and a second backfill for a date that
already has one. A replayed record call therefore cannot inflate the
count of record.

SEND-IDENTITY GUARD (the user, Dec 3, 2026 — the Nov 21, 2026 Rick
Shukis mistake, fixed in code): on Nov 21, 2026 the run meant to
invite the contacto target Rick Russell, but an automated "Invite
Rick" action matched the Connect button in a profile SIDEBAR for a
different man, Rick Shukis, and a bare invitation went to him. He was
not a contacto target, was never code-accepted, and the send was
never recorded — only the Sent-People counter reconciliation (delta
31 vs 30 recorded) exposed it. The prose fix ("use only each
profile's own More menu / primary Connect control") is now code:

  * BEFORE the click — `spine.py invite clearance` runs
    check_send_clearance: code returns CLEARED only when the packet's
    person is in the day's code-accepted pool, the send surface is
    the target's own profile page ("profile_page" — a search result,
    a sidebar, "people also viewed", My Network, or anything else is
    REFUSED), the name displayed on that page matches the target's
    name exactly (normalize_person equality), and the page URL's
    /in/<slug> is the SAME slug as the contacto link code accepted
    into the pool. A sidebar Connect for another person can never
    clear: the page it sits on is not that person's profile.
  * AFTER the send — record_invites, when the guard is enforced
    (spine.py passes it from rules.yaml
    invitations.send_identity_guard; the outreach run always runs
    enforced), re-checks the same identity fields on the record
    packet AND requires "sent_to" — the recipient name as verified in
    the Sent view — to equal the target. A recipient who is not the
    code-accepted target can therefore never be recorded as a
    verified send: the record is REFUSED and reported back in the
    result's refused list, and the send stays visible exactly the way
    the Shukis send was — as a counter discrepancy, never as a count.
  * A bare invitation (note false) is refused under the guard too:
    every outreach send carries its personalized note, and a
    one-click sidebar connect — the exact shape of the Nov 21 error —
    cannot attach one.

Name equality is normalize_person equality (casefolded, whitespace
collapsed) — the same identity the duplicate guard uses; a profile
displaying anything beyond the target's name does not clear, and the
run records a skip instead (fail closed, like every other guard).

Dates are America/Chicago dates (the `day` key on every event); a
send's day comes from its own timestamp, never from the reader's
clock, so a backfill and a live run can never disagree about which
day a send belongs to.
"""
from __future__ import annotations

import re
from datetime import datetime, time as dtime
from pathlib import Path

import events as events_mod
from state import CT

DEFAULT_DAILY_TARGET = 30
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

# The fallback source label (the user, Dec 4, 2026 — mirrors
# outreach_targets.LINKEDIN_SEARCH_SOURCE): people found by LinkedIn
# People Search after contacto exhaustion. Kept as a literal here so
# this module never imports the targets module at load time.
LINKEDIN_SEARCH_SOURCE = "linkedin_search"

# POOL-FIRST defaults (the user, Nov 30, 2026 — "replenish enough
# before the sending; fix this in code"). Config lives in rules.yaml
# invitations.pool_first; these are the fallbacks when the block is
# absent. buffer_fraction: the pool of code-accepted, not-yet-worked
# people must cover the remaining quota times (1 + fraction) before
# sending may start — profile verification always burns some of the
# pool (Nov 30, 2026: 16 of 39 accepted failed verification), so a
# pool exactly equal to the quota cannot finish the day.
# min_finding_rounds / dry_rounds: an exhaustion claim is a CODE
# verdict, never run prose — it requires at least this many recorded
# finding rounds today AND this many most-recent consecutive rounds
# that added zero new accepted targets.
# min_us_rounds_before_exhaustion (the user, Dec 3, 2026 — the
# replenishment floor): EXHAUSTED additionally requires at least
# this many HEALTHY US-region rounds. Wu's standing instruction
# (Nov 24, 2026) is that contacto can never be run out — when the
# applied-job contacts are exhausted, replenishment keeps drawing
# fresh AI/ML/Data postings, California first, then US-wide. On
# Dec 3, 2026 the day closed EXHAUSTED after ONE US round; a single
# US round can never again be enough. The live floor values live in
# rules.yaml invitations.pool_first; these are the fallbacks.
DEFAULT_POOL_CFG = {
    "buffer_fraction": 0.5,
    "min_finding_rounds_before_exhaustion": 4,
    "dry_rounds_before_exhaustion": 2,
    "min_us_rounds_before_exhaustion": 3,
}


def _valid_date(day) -> str:
    day = str(day or "")
    if not _DATE_RE.fullmatch(day):
        raise ValueError(f"REFUSED — day must be YYYY-MM-DD, got: {day!r}. "
                         f"Nothing was written.")
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"REFUSED — not a real calendar date: {day!r}. "
                         f"Nothing was written.")
    return day


def normalize_person(name) -> str:
    """Name identity for the duplicate guard: casefolded, whitespace
    collapsed. Deliberately nothing cleverer — two different people
    who share a name on the same day are the run's problem to
    disambiguate (it can record the second under a fuller name), and
    a too-clever normalizer would merge strangers."""
    return " ".join(str(name or "").split()).casefold()


def _ct_day(ts_iso: str) -> str:
    dt = events_mod._parse_ts(ts_iso)
    if dt is None:
        raise ValueError(f"REFUSED — unparseable timestamp: {ts_iso!r}. "
                         f"Nothing was written.")
    return dt.astimezone(CT).strftime("%Y-%m-%d")


def _noon_ct(day: str) -> str:
    """A deterministic stamp for a backfilled day: noon CT that date
    (zoneinfo resolves CDT/CST). Backfilled events are aggregates;
    their position inside the day carries no meaning."""
    dt = datetime.combine(datetime.strptime(day, "%Y-%m-%d").date(),
                          dtime(12, 0), tzinfo=CT)
    return dt.isoformat()


def invite_events(events_path) -> list[dict]:
    """The invitation slice of the event book, in file order."""
    return [e for e in events_mod.read_events(events_path)
            if str(e.get("type", "")).startswith("invite_")]


def _sent_index(events: list[dict]) -> set[tuple[str, str]]:
    return {(normalize_person(e.get("who")), str(e.get("day")))
            for e in events if e.get("type") == "invite_sent"}


def _validate_send(packet) -> dict:
    """One send packet -> the event fields, or a REFUSED ValueError.
    Packet shape (data only): {"person": str (required),
    "note": bool (required — was a note attached), "company": str
    (optional), "role": str (optional), "ts": ISO str (optional,
    defaults to now), "source": str (required — the user, Nov 14, 2026:
    ALL outreach comes from contacto, burned into code; a send whose
    source is missing or is not contacto is REFUSED, so a
    LinkedIn-found invitation can never enter the count of record —
    with the ONE scoped exception of Dec 4, 2026: source
    "linkedin_search" is a recognised label here, and record_invites
    admits it ONLY when the day's code-accepted pool row for that
    person itself carries source "linkedin_search", i.e. code
    accepted them through the exhaustion-gated fallback in
    outreach_targets; a linkedin_search send to anyone else is
    refused there)}."""
    if not isinstance(packet, dict):
        raise ValueError("REFUSED — an invite packet must be a JSON "
                         "object. Nothing was written.")
    who = " ".join(str(packet.get("person") or "").split())
    if not who:
        raise ValueError("REFUSED — an invite record must name the "
                         "person (packet key 'person'). Nothing was "
                         "written.")
    if len(who) > 160:
        raise ValueError("REFUSED — person name is implausibly long "
                         f"({len(who)} chars). Nothing was written.")
    note = packet.get("note")
    if not isinstance(note, bool):
        raise ValueError("REFUSED — packet key 'note' must be true or "
                         "false (was a note attached to the "
                         "invitation?). Nothing was written.")
    # CONTACTO ONLY (the user, Nov 14, 2026 — burned into code): every
    # recorded send must name its source, and the accepted source is
    # contacto (a saved-contacts hit from contacto step 0 counts —
    # it is part of contacto). A missing or non-contacto source means
    # the person was found on LinkedIn, which is not an outreach
    # source at all anymore; the send is refused and never counted.
    # THE ONE EXCEPTION (the user, Dec 4, 2026): the label
    # "linkedin_search" passes THIS shape check so record_invites can
    # apply the real gate — the send records only when the person's
    # code-accepted pool row for the day carries that same source,
    # which outreach_targets grants solely after a code-computed
    # EXHAUSTED verdict. Any other spelling of a LinkedIn source
    # (my_network, people_search, ...) is still refused right here.
    src = " ".join(str(packet.get("source") or "").split()).lower()
    if not src:
        raise ValueError("REFUSED — packet key 'source' is required "
                         "and must be 'contacto' (the user, Nov 14, 2026: "
                         "all outreach comes from contacto). Nothing "
                         "was written.")
    if src != LINKEDIN_SEARCH_SOURCE and not any(
            k in src for k in
            ("contacto", "saved_contact", "saved contact")):
        raise ValueError("REFUSED — source is not contacto "
                         f"({src!r}); LinkedIn-found people are not "
                         "an outreach source (the user, Nov 14, 2026). "
                         "Nothing was written.")
    fields: dict = {"who": who, "note": note, "source": src}
    for key in ("company", "role"):
        val = packet.get(key)
        if val is not None:
            val = " ".join(str(val).split())
            if val:
                fields[key] = val[:160]
    ts = packet.get("ts")
    ts = str(ts) if ts else events_mod.now_iso()
    fields["day"] = _ct_day(ts)
    fields["_ts"] = ts
    return fields


# ------------------------------------------------------------------
# SEND-IDENTITY GUARD (the user, Dec 3, 2026 — see the module
# docstring for the Nov 21, 2026 Rick Shukis mistake this makes
# impossible). Two code gates share _identity_errors:
#   * check_send_clearance — BEFORE the Connect click: may this send
#     start, on this page, for this target?
#   * record_invites with send_identity_guard=True — AFTER the send:
#     may this send enter the count of record?
# ------------------------------------------------------------------

# The ONLY surface a send may start from: the target's own profile
# page. Every other value — "search_results", "sidebar",
# "people_also_viewed", "my_network", a missing surface — is refused.
SEND_SURFACE_PROFILE_PAGE = "profile_page"

_PROFILE_URL_RE = re.compile(r"linkedin\.com/in/([^/?#\s]+)",
                             re.IGNORECASE)


def profile_slug(url) -> str | None:
    """The /in/<slug> of a LinkedIn profile URL, casefolded and
    URL-decoded; None when the URL is not a profile URL at all (a
    search-results URL, a company page, a feed URL). Slugs are the
    identity the guard compares: two different people never share
    one, and the same person's slug is the same on the contacto link
    and on their profile page."""
    import urllib.parse
    m = _PROFILE_URL_RE.search(str(url or ""))
    if not m:
        return None
    slug = urllib.parse.unquote(m.group(1)).strip().casefold()
    return slug or None


def _pool_index(events: list[dict]) -> dict:
    """day -> {normalized name: invite_target_accepted row} — the
    code-accepted pool, read from the book. The FIRST row for a name
    wins (record_accepted never double-writes a name into a day)."""
    out: dict[str, dict[str, dict]] = {}
    for e in events:
        if e.get("type") != "invite_target_accepted":
            continue
        key = normalize_person(e.get("who"))
        if key:
            out.setdefault(str(e.get("day") or ""), {}) \
               .setdefault(key, e)
    return out


def _identity_errors(packet: dict, person: str, pool_row,
                     *, for_record: bool) -> list[str]:
    """Every send-identity violation on one packet, as refusal
    strings (empty list = the identity checks pass). `person` is the
    code-accepted target the send claims to be for; `pool_row` is
    that target's invite_target_accepted row for the send's day, or
    None when code never accepted them. for_record adds the
    post-send checks (the Sent-view recipient and the note) that a
    pre-click clearance cannot know yet."""
    errs: list[str] = []
    if pool_row is None:
        errs.append(
            f"target_not_code_accepted: {person!r} is not in the "
            f"day's code-accepted pool — a send to anyone code did "
            f"not accept is not a verified send")
    surface = " ".join(str(packet.get("surface") or "").split()).lower()
    if surface != SEND_SURFACE_PROFILE_PAGE:
        errs.append(
            f"send_surface_not_profile_page: surface is "
            f"{surface or '(missing)'!r}; a send may only start from "
            f"the target's own profile page ('profile_page') — never "
            f"a search result, a sidebar, 'people also viewed', or "
            f"My Network")
    profile_name = " ".join(str(packet.get("profile_name") or "").split())
    if not profile_name:
        errs.append(
            "profile_name_missing: the packet must name the person "
            "exactly as displayed on the profile page the send "
            "started from")
    elif normalize_person(profile_name) != normalize_person(person):
        errs.append(
            f"profile_name_mismatch: the profile page displays "
            f"{profile_name!r} but the code-accepted target is "
            f"{person!r} — abort this send; the Connect control in "
            f"front of you is not this target's")
    profile_url = " ".join(str(packet.get("profile_url") or "").split())
    slug = profile_slug(profile_url)
    if not profile_url:
        errs.append(
            "profile_url_missing: the packet must carry the URL of "
            "the profile page the send started from")
    elif slug is None:
        errs.append(
            f"profile_url_not_a_profile_page: {profile_url!r} is "
            f"not a linkedin.com/in/ profile URL — the send did not "
            f"start on a profile page")
    elif pool_row is not None:
        want = profile_slug(pool_row.get("link"))
        if want is not None and slug != want:
            errs.append(
                f"profile_url_not_target_profile: the send started "
                f"on /in/{slug} but the contacto link code accepted "
                f"for {person!r} is /in/{want} — the page in front "
                f"of you is not the target's own profile")
    if for_record:
        sent_to = " ".join(str(packet.get("sent_to") or "").split())
        if not sent_to:
            errs.append(
                "sent_to_missing: the record must name the recipient "
                "exactly as verified in the Sent view")
        elif normalize_person(sent_to) != normalize_person(person):
            errs.append(
                f"recipient_mismatch: the Sent view shows the "
                f"invitation went to {sent_to!r}, not the "
                f"code-accepted target {person!r} — this is a "
                f"discrepancy to surface, never a verified send")
        if packet.get("note") is not True:
            errs.append(
                "bare_invitation_no_note: every outreach send "
                "carries its personalized note; a note-less send "
                "cannot be recorded (a one-click sidebar connect "
                "attaches no note)")
    return errs


def check_send_clearance(events_path, packet, day=None) -> dict:
    """The PRE-CLICK gate (the user, Dec 3, 2026): may the run start
    a send to this target from the page in front of it? Packet
    (data only): {"person": the code-accepted target, "profile_name":
    the name displayed on the open page, "profile_url": the open
    page's URL, "surface": "profile_page"}. Returns {"verdict":
    "CLEARED" | "REFUSED", "person", "day", "reasons": [...]}. Pure
    read — a clearance writes nothing; the record step re-checks
    everything, so a run that skips clearance still cannot get a
    wrong send counted."""
    if not isinstance(packet, dict):
        raise ValueError("REFUSED — a clearance packet must be a "
                         "JSON object. Nothing was written.")
    person = " ".join(str(packet.get("person") or "").split())
    if not person:
        raise ValueError("REFUSED — a clearance packet must name "
                         "the target (packet key 'person'). Nothing "
                         "was written.")
    if day:
        day = _valid_date(day)
    elif packet.get("day"):
        day = _valid_date(packet.get("day"))
    else:
        day = _ct_day(events_mod.now_iso())
    pool = _pool_index(invite_events(events_path))
    row = pool.get(day, {}).get(normalize_person(person))
    errs = _identity_errors(packet, person, row, for_record=False)
    return {"verdict": "REFUSED" if errs else "CLEARED",
            "person": person, "day": day, "reasons": errs}


def record_invites(events_path, packet, send_identity_guard=False) -> dict:
    """Record one send (a single packet) or several ({"invites":
    [packet, ...]}) — the outreach run calls this after each batch of
    verified sends. Each send is validated and duplicate-checked
    BEFORE its line is written; a refused send writes nothing and is
    reported back in the result, never raised over the sends that
    landed. A wholly malformed packet raises (nothing written).

    send_identity_guard (the user, Dec 3, 2026): when True — spine.py
    passes it from rules.yaml invitations.send_identity_guard, and
    the outreach run always runs enforced — each packet must ALSO
    carry the send-identity fields {"profile_name", "profile_url",
    "surface", "sent_to"} and pass _identity_errors against the
    day's code-accepted pool; a failing send is refused like any
    other and the verified identity evidence (profile_url, sent_to)
    is stored on the event. Direct engine callers (tests, one-off
    tools) keep the pre-guard behaviour by default.

    Independently of the guard flag, a send labelled
    "linkedin_search" (the user, Dec 4, 2026 fallback) records only
    when the day's pool row for that person carries the same source
    — proof code accepted them through the exhaustion-gated
    fallback path in outreach_targets."""
    if isinstance(packet, dict) and isinstance(packet.get("invites"), list):
        packets = packet["invites"]
    elif isinstance(packet, dict):
        packets = [packet]
    else:
        raise ValueError("REFUSED — invite packet must be a JSON object "
                         "or {\"invites\": [...]}. Nothing was written.")
    events = invite_events(events_path)
    seen = _sent_index(events)
    # The pool index serves the send-identity guard AND the
    # linkedin_search fallback gate below; build it when either
    # needs it.
    _needs_pool = send_identity_guard or any(
        isinstance(p, dict)
        and " ".join(str(p.get("source") or "").split()).lower()
        == LINKEDIN_SEARCH_SOURCE
        for p in packets)
    pool = _pool_index(events) if _needs_pool else {}
    recorded, refused = [], []
    for pkt in packets:
        try:
            fields = _validate_send(pkt)
        except ValueError as exc:
            refused.append({"packet": pkt, "error": str(exc)})
            continue
        if fields["source"] == LINKEDIN_SEARCH_SOURCE:
            # LINKEDIN-SEARCH FALLBACK GATE (the user, Dec 4, 2026):
            # a linkedin_search send records ONLY when code accepted
            # that person into the day's pool AS a linkedin_search
            # target — acceptance that outreach_targets grants solely
            # when the fallback is enabled and the pool verdict,
            # computed from the recorded rounds, is EXHAUSTED. A
            # linkedin_search send to a contacto-accepted person, or
            # to anyone code never accepted, is refused: the label
            # alone never earns a count.
            row = pool.get(fields["day"], {}).get(
                normalize_person(fields["who"]))
            row_src = " ".join(
                str((row or {}).get("source") or "").split()).lower()
            if row is None or row_src != LINKEDIN_SEARCH_SOURCE:
                refused.append({
                    "packet": pkt,
                    "error": "REFUSED — LINKEDIN-SEARCH FALLBACK: "
                             f"{fields['who']} was not code-accepted "
                             f"as a linkedin_search target for "
                             f"{fields['day']} (the fallback opens "
                             f"only on a code-computed EXHAUSTED pool "
                             f"verdict). Nothing was written for this "
                             f"send."})
                continue
        if send_identity_guard:
            row = pool.get(fields["day"], {}).get(
                normalize_person(fields["who"]))
            errs = _identity_errors(pkt, fields["who"], row,
                                    for_record=True)
            if errs:
                refused.append({
                    "packet": pkt,
                    "error": "REFUSED — SEND-IDENTITY GUARD: "
                             + "; ".join(errs)
                             + ". Nothing was written for this send."})
                continue
            fields["profile_url"] = " ".join(
                str(pkt.get("profile_url") or "").split())[:300]
            fields["sent_to"] = " ".join(
                str(pkt.get("sent_to") or "").split())[:160]
        key = (normalize_person(fields["who"]), fields["day"])
        if key in seen:
            refused.append({
                "packet": pkt,
                "error": f"REFUSED — duplicate: an invitation to "
                         f"{fields['who']} is already recorded for "
                         f"{fields['day']} in the event book "
                         f"(invitations duplicate guard). Nothing was "
                         f"written for this send."})
            continue
        ts = fields.pop("_ts")
        recorded.append(events_mod.append_invite_event(
            events_path, "invite_sent", fields, ts=ts))
        seen.add(key)
    return {"recorded": recorded, "refused": refused}


def record_counter(events_path, phase, value, day=None,
                   mark=None, ts=None) -> dict:
    """Record one reading of LinkedIn's Sent-People counter
    (phase: "start" | "end" of a day's run). One reading per
    day+phase: a second is a replay and is refused."""
    if phase not in ("start", "end"):
        raise ValueError(f"REFUSED — counter phase must be 'start' or "
                         f"'end', got: {phase!r}. Nothing was written.")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"REFUSED — counter value must be a "
                         f"non-negative integer, got: {value!r}. "
                         f"Nothing was written.")
    ts = str(ts) if ts else events_mod.now_iso()
    day = _valid_date(day) if day else _ct_day(ts)
    for e in invite_events(events_path):
        if (e.get("type") == "invite_counter" and e.get("day") == day
                and e.get("phase") == phase):
            raise ValueError(
                f"REFUSED — a {phase} counter snapshot for {day} is "
                f"already recorded ({e.get('counter')}); a second "
                f"reading is a replay. Nothing was written.")
    fields: dict = {"day": day, "phase": phase, "counter": value}
    if mark:
        fields["mark"] = str(mark)
    return events_mod.append_invite_event(
        events_path, "invite_counter", fields, ts=ts)


def record_backfill(events_path, days, counters=()) -> dict:
    """THE RECONCILIATION / BACKFILL PATH (one-time, by hand — the
    #182/#187 precedent): seed aggregate history that predates code
    tracking. `days`: [{"date": "YYYY-MM-DD", "count": int}, ...] —
    one invite_backfill event per day, NO person names (the history
    is counts only; inventing names would corrupt the record).
    `counters`: [{"date", "phase", "counter"}, ...] — seeded
    Sent-People readings, marked "backfill". Idempotent per day: a
    day (or day+phase) already seeded is SKIPPED and reported, never
    double-counted. Returns {appended, skipped, counters_appended,
    counters_skipped}."""
    events = invite_events(events_path)
    done_days = {str(e.get("day")) for e in events
                 if e.get("type") == "invite_backfill"}
    done_snaps = {(str(e.get("day")), str(e.get("phase")))
                  for e in events if e.get("type") == "invite_counter"}
    appended, skipped = [], []
    for row in days:
        if not isinstance(row, dict):
            raise ValueError("REFUSED — backfill days must be objects "
                             "{\"date\": ..., \"count\": ...}. Nothing "
                             "further was written.")
        day = _valid_date(row.get("date"))
        n = row.get("count")
        if isinstance(n, bool) or not isinstance(n, int) or n <= 0 \
                or n > 1000:
            raise ValueError(f"REFUSED — backfill count for {day} must "
                             f"be a positive integer, got: {n!r}. "
                             f"Nothing further was written.")
        if day in done_days:
            skipped.append({"date": day, "count": n,
                            "reason": "already backfilled"})
            continue
        appended.append(events_mod.append_invite_event(
            events_path, "invite_backfill",
            {"day": day, "n": n, "mark": "backfill"}, ts=_noon_ct(day)))
        done_days.add(day)
    c_appended, c_skipped = [], []
    for row in counters or ():
        day = _valid_date(row.get("date"))
        phase = row.get("phase")
        if phase not in ("start", "end"):
            raise ValueError(f"REFUSED — backfill counter phase for "
                             f"{day} must be 'start' or 'end'. Nothing "
                             f"further was written.")
        value = row.get("counter")
        if isinstance(value, bool) or not isinstance(value, int) \
                or value < 0:
            raise ValueError(f"REFUSED — backfill counter for {day} "
                             f"must be a non-negative integer. Nothing "
                             f"further was written.")
        if (day, phase) in done_snaps:
            c_skipped.append({"date": day, "phase": phase,
                              "reason": "already recorded"})
            continue
        c_appended.append(events_mod.append_invite_event(
            events_path, "invite_counter",
            {"day": day, "phase": phase, "counter": value,
             "mark": "backfill"}, ts=_noon_ct(day)))
        done_snaps.add((day, phase))
    return {"appended": appended, "skipped": skipped,
            "counters_appended": c_appended,
            "counters_skipped": c_skipped}


def compute_status(events_path, date=None,
                   target: int = DEFAULT_DAILY_TARGET) -> dict:
    """Fold the invitation slice of the book into the numbers every
    consumer quotes. Pure read; no writes.

    Returns {date, target, sent_on_date, remaining_today, all_time,
    by_day {date: {sent, backfill, total}},
    counter: {date, start, end, counter_delta, recorded_that_day,
              discrepancy, reconciled, prior_end, drift_from_prior_end}}
    where discrepancy = counter_delta - recorded_that_day (None when
    the day has no start+end snapshot pair; reconciled is then None
    too), and drift_from_prior_end = today's start reading minus the
    latest end reading on any earlier day (the Nov 10, 2026 flake:
    start 1,174 vs the Nov 9 end 1,178 -> drift -4)."""
    events = invite_events(events_path)
    by_day: dict[str, dict] = {}

    def _slot(day: str) -> dict:
        return by_day.setdefault(day, {"sent": 0, "backfill": 0,
                                       "total": 0})

    snaps: dict[tuple[str, str], int] = {}
    for e in events:
        etype = e.get("type")
        day = str(e.get("day") or "")
        if not day:
            continue
        if etype == "invite_sent":
            _slot(day)["sent"] += 1
        elif etype == "invite_backfill":
            _slot(day)["backfill"] += int(e.get("n") or 0)
        elif etype == "invite_counter":
            snaps[(day, str(e.get("phase")))] = int(e.get("counter") or 0)
    all_time = 0
    for slot in by_day.values():
        slot["total"] = slot["sent"] + slot["backfill"]
        all_time += slot["total"]
    date = _valid_date(date) if date else datetime.now(CT).strftime("%Y-%m-%d")
    sent_on_date = by_day.get(date, {"total": 0})["total"]
    start = snaps.get((date, "start"))
    end = snaps.get((date, "end"))
    counter_delta = (end - start) if (start is not None
                                      and end is not None) else None
    discrepancy = (counter_delta - sent_on_date
                   if counter_delta is not None else None)
    prior_end = None
    for (d, phase), val in sorted(snaps.items()):
        if phase == "end" and d < date:
            prior_end = val  # sorted by day: the latest earlier end wins
    drift = (start - prior_end) if (start is not None
                                    and prior_end is not None) else None
    return {
        "date": date,
        "target": int(target),
        "sent_on_date": sent_on_date,
        "remaining_today": max(0, int(target) - sent_on_date),
        "all_time": all_time,
        "by_day": dict(sorted(by_day.items())),
        "counter": {
            "date": date, "start": start, "end": end,
            "counter_delta": counter_delta,
            "recorded_that_day": sent_on_date,
            "discrepancy": discrepancy,
            "reconciled": (discrepancy == 0
                           if discrepancy is not None else None),
            "prior_end": prior_end,
            "drift_from_prior_end": drift,
        },
    }


# ------------------------------------------------------------------
# POOL-FIRST (the user, Nov 30, 2026: "Why don't u replenish enough
# before the sending? Fix this in code.")
#
# What went wrong on Nov 30, 2026: the run interleaved finding and
# sending, code accepted 39 people, and 16 of them burned at profile
# verification (11 already Pending from earlier days, 1 already a
# connection, the rest mismatches / dead profiles). Finding had
# already stopped, so the day closed at 23 of 30 with the pool
# "exhausted" as a prose claim after just two finding rounds.
#
# The pool discipline now lives here, in code:
#   * `spine.py invite targets` records every ACCEPTED target as an
#     invite_target_accepted event — the day's pool is a code record;
#   * validate_targets refuses anyone the book already knows (see
#     outreach_targets.exclude_map);
#   * profile-verification failures come back through record_skips,
#     so code watches the pool shrink in real time;
#   * every finding round is recorded through record_finding_round;
#   * compute_pool returns the ONE verdict the run obeys:
#       QUOTA_MET   — the day's target is already sent; stop.
#       POOL_READY  — pool_available >= pool_needed; sending may
#                     start (or continue).
#       POOL_SHORT  — keep finding; sending may NOT start, and a run
#                     already sending must return to finding.
#       EXHAUSTED   — the only verdict under which a run may end
#                     short: at least min_finding_rounds recorded
#                     rounds today AND the most recent
#                     dry_rounds rounds each added ZERO new accepted
#                     targets. Anything less is POOL_SHORT.
#
# FAILED ROUNDS + THE US REPLENISHMENT FLOOR (the user, Dec 3,
# 2026): the Dec 3, 2026 run closed EXHAUSTED at 0 of 30 after 4
# rounds (1 applied + 2 CA + only 1 US-wide) in which contacto
# NAMED people for the applied jobs and the replenishment postings
# but returned NO exact LinkedIn profile URL for anyone — under the
# never-guess rule nobody could be code-accepted, so contacto data
# failures burned all four rounds and the run stopped after a
# single US round. Two code rules now prevent that close:
#   * a round whose candidates carried NO usable profile URL
#     (candidates > 0, with_urls == 0) is a FAILED round: it is
#     excluded from the exhaustion arithmetic entirely — it counts
#     neither toward min_finding_rounds nor toward the dry trailing
#     run — and the run retries with FRESH postings instead of
#     treating the supply as dry;
#   * EXHAUSTED additionally requires at least
#     min_us_rounds_before_exhaustion HEALTHY US-region rounds:
#     Wu's standing instruction (Nov 24, 2026) is that contacto can
#     never be run out, so the US-wide replenishment supply must be
#     genuinely worked — California first, then US-wide, round
#     after round — before a day may close short.
# ------------------------------------------------------------------


def exclude_map(events_path, day: str) -> dict:
    """normalized name -> refusal reason for validate_targets, built
    from the book: everyone ever recorded invite_sent (any day) is
    already_invited_recorded; everyone accepted into `day`'s pool is
    already_accepted_today; everyone skipped on `day` is
    already_skipped_today. Later (more specific) reasons win."""
    day = _valid_date(day)
    out: dict[str, str] = {}
    for e in invite_events(events_path):
        who = normalize_person(e.get("who"))
        if not who:
            continue
        etype = e.get("type")
        if etype == "invite_sent":
            out[who] = "already_invited_recorded"
        elif etype == "invite_target_accepted" and e.get("day") == day:
            out[who] = "already_accepted_today"
        elif etype == "invite_skip" and e.get("day") == day:
            out[who] = "already_skipped_today"
    return out


def record_accepted(events_path, rows, day: str,
                    round_no=None) -> dict:
    """Record code-accepted targets into the day's pool (one
    invite_target_accepted event per NEW name; a name already in the
    day's pool is skipped, never double-counted). Called by
    `spine.py invite targets` with exactly the rows code accepted."""
    day = _valid_date(day)
    existing = {normalize_person(e.get("who"))
                for e in invite_events(events_path)
                if e.get("type") == "invite_target_accepted"
                and e.get("day") == day}
    recorded, skipped = [], []
    for row in rows or []:
        who = " ".join(str(row.get("person") or "").split())
        key = normalize_person(who)
        if not who or key in existing:
            skipped.append({"person": who,
                            "reason": "already_in_pool_today"})
            continue
        fields: dict = {"who": who, "day": day,
                        "source": str(row.get("source") or "contacto")}
        for key2, src in (("company", "company"), ("role", "role")):
            val = row.get(src)
            if val:
                fields[key2] = " ".join(str(val).split())[:160]
        # The contacto profile link rides into the pool (Dec 3, 2026):
        # the send-identity guard compares the slug of the page a
        # send starts from against this link's slug. Older pool rows
        # carry no link; the guard then falls back to the profile-URL
        # form check only (see _identity_errors).
        link = " ".join(str(row.get("link") or "").split())
        if link:
            fields["link"] = link[:300]
        if row.get("replenishment") is True:
            fields["replenishment"] = True
        if isinstance(round_no, int) and round_no > 0:
            fields["round"] = round_no
        recorded.append(events_mod.append_invite_event(
            events_path, "invite_target_accepted", fields))
        existing.add(key)
    return {"recorded": recorded, "skipped": skipped}


def record_skips(events_path, packet, day: str | None = None) -> dict:
    """Record profile-verification skips: {"skips": [{"person",
    "reason", "company"?}, ...]} (a single object also works). One
    invite_skip event per person per day; a repeat is refused and
    reported, never double-written. Reasons are the run's short
    codes (already_pending, already_connected, employer_mismatch,
    profile_gone, left_company, ...)."""
    if isinstance(packet, dict) and isinstance(packet.get("skips"), list):
        rows = packet["skips"]
    elif isinstance(packet, dict):
        rows = [packet]
    else:
        raise ValueError("REFUSED — skip packet must be a JSON object "
                         "or {\"skips\": [...]}. Nothing was written.")
    events = invite_events(events_path)
    done = {(normalize_person(e.get("who")), str(e.get("day")))
            for e in events if e.get("type") == "invite_skip"}
    recorded, refused = [], []
    for row in rows:
        if not isinstance(row, dict):
            refused.append({"packet": row,
                            "error": "REFUSED — skip row must be an object"})
            continue
        who = " ".join(str(row.get("person") or "").split())
        reason = " ".join(str(row.get("reason") or "").split())
        if not who or not reason:
            refused.append({"packet": row, "error":
                            "REFUSED — a skip needs 'person' and 'reason'. "
                            "Nothing was written for this row."})
            continue
        sday = _valid_date(row.get("day")) if row.get("day") else \
            _valid_date(day) if day else _ct_day(events_mod.now_iso())
        if (normalize_person(who), sday) in done:
            refused.append({"packet": row, "error":
                            f"REFUSED — a skip for {who} on {sday} is "
                            f"already recorded. Nothing was written."})
            continue
        fields = {"who": who, "day": sday, "reason": reason[:80]}
        if row.get("company"):
            fields["company"] = " ".join(
                str(row["company"]).split())[:160]
        recorded.append(events_mod.append_invite_event(
            events_path, "invite_skip", fields))
        done.add((normalize_person(who), sday))
    return {"recorded": recorded, "refused": refused}


def record_finding_round(events_path, packet,
                         day: str | None = None) -> dict:
    """Record ONE contacto finding round: {"round": int (required,
    1-based, unique per day), "postings": int, "candidates": int
    (every person contacto named this round), "with_urls": int (of
    those, how many carried an exact, usable LinkedIn profile URL —
    the only ones a targets packet may carry), "region":
    "applied"|"ca"|"us"}. A round with candidates > 0 and
    with_urls == 0 is a FAILED round (the user, Dec 3, 2026):
    compute_pool excludes it from the exhaustion arithmetic, and
    the run retries with fresh postings. A second record for the
    same round number on the same day is REFUSED — rounds are
    evidence for the exhaustion verdict and are never rewritten."""
    if not isinstance(packet, dict):
        raise ValueError("REFUSED — a finding-round packet must be a "
                         "JSON object. Nothing was written.")
    rnd = packet.get("round")
    if isinstance(rnd, bool) or not isinstance(rnd, int) or rnd < 1:
        raise ValueError(f"REFUSED — 'round' must be a positive "
                         f"integer, got: {rnd!r}. Nothing was written.")
    sday = _valid_date(packet.get("day")) if packet.get("day") else \
        _valid_date(day) if day else _ct_day(events_mod.now_iso())
    for e in invite_events(events_path):
        if e.get("type") == "invite_finding_round" \
                and e.get("day") == sday and e.get("round") == rnd:
            raise ValueError(
                f"REFUSED — finding round {rnd} for {sday} is already "
                f"recorded. Nothing was written.")
    fields: dict = {"day": sday, "round": rnd}
    for key in ("postings", "candidates", "with_urls"):
        val = packet.get(key)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            fields[key] = val
    region = str(packet.get("region") or "").strip().lower()
    if region in ("applied", "ca", "us"):
        fields["region"] = region
    return events_mod.append_invite_event(
        events_path, "invite_finding_round", fields)


def compute_pool(events_path, date=None, target: int = DEFAULT_DAILY_TARGET,
                 pool_cfg: dict | None = None) -> dict:
    """Fold the day's pool events into the verdict the run obeys.

    pool_available = people accepted today who have neither been
    sent nor skipped today. pool_needed = ceil(remaining *
    (1 + buffer_fraction)) — the buffer exists because profile
    verification always burns part of the pool. Verdicts:
    QUOTA_MET / POOL_READY / POOL_SHORT / EXHAUSTED (see the
    pool-first block comment above for the exact rules)."""
    import math
    cfg = dict(DEFAULT_POOL_CFG)
    for key, val in (pool_cfg or {}).items():
        if key in cfg and val is not None:
            cfg[key] = val
    buffer_fraction = float(cfg["buffer_fraction"])
    min_rounds = int(cfg["min_finding_rounds_before_exhaustion"])
    dry_needed = int(cfg["dry_rounds_before_exhaustion"])
    min_us_rounds = int(cfg["min_us_rounds_before_exhaustion"])

    status = compute_status(events_path, date=date, target=target)
    day = status["date"]
    sent = status["sent_on_date"]
    remaining = status["remaining_today"]

    accepted: dict[str, dict] = {}
    accepted_by_round: dict[int, int] = {}
    skipped_names: set[str] = set()
    rounds: dict[int, dict] = {}
    for e in invite_events(events_path):
        if e.get("day") != day:
            continue
        etype = e.get("type")
        if etype == "invite_target_accepted":
            key = normalize_person(e.get("who"))
            if key and key not in accepted:
                accepted[key] = e
                rnd = e.get("round")
                if isinstance(rnd, int):
                    accepted_by_round[rnd] = \
                        accepted_by_round.get(rnd, 0) + 1
        elif etype == "invite_skip":
            key = normalize_person(e.get("who"))
            if key:
                skipped_names.add(key)
        elif etype == "invite_finding_round":
            rnd = e.get("round")
            if isinstance(rnd, int):
                rounds[rnd] = e
    sent_names = {normalize_person(e.get("who"))
                  for e in invite_events(events_path)
                  if e.get("type") == "invite_sent" and e.get("day") == day}
    pool_available = sum(
        1 for key in accepted
        if key not in sent_names and key not in skipped_names)
    pool_needed = int(math.ceil(remaining * (1.0 + buffer_fraction))) \
        if remaining > 0 else 0

    def _failed_round(e) -> bool:
        """A FAILED round (the user, Dec 3, 2026): contacto returned
        people (candidates > 0) but NONE carried a usable profile
        URL (with_urls recorded as 0) — a contacto data failure, not
        evidence the supply is dry. Rounds recorded before with_urls
        existed carry no such evidence and stay healthy."""
        cand = e.get("candidates")
        urls = e.get("with_urls")
        return (isinstance(cand, int) and not isinstance(cand, bool)
                and cand > 0
                and isinstance(urls, int) and not isinstance(urls, bool)
                and urls == 0)

    round_numbers = sorted(rounds)
    failed_numbers = [r for r in round_numbers if _failed_round(rounds[r])]
    healthy_numbers = [r for r in round_numbers
                       if r not in set(failed_numbers)]
    us_rounds = sum(1 for r in healthy_numbers
                    if str(rounds[r].get("region") or "") == "us")
    dry_trailing = 0
    for rnd in reversed(healthy_numbers):
        if accepted_by_round.get(rnd, 0) == 0:
            dry_trailing += 1
        else:
            break

    if remaining == 0:
        verdict = "QUOTA_MET"
    elif pool_available >= pool_needed:
        verdict = "POOL_READY"
    elif (len(healthy_numbers) >= min_rounds
          and dry_trailing >= dry_needed
          and us_rounds >= min_us_rounds):
        verdict = "EXHAUSTED"
    else:
        verdict = "POOL_SHORT"
    return {
        "date": day, "target": int(target), "sent": sent,
        "remaining": remaining,
        "accepted_today": len(accepted),
        "skipped_today": len([k for k in skipped_names if k in accepted]),
        "pool_available": pool_available,
        "pool_needed": pool_needed,
        "buffer_fraction": buffer_fraction,
        "finding_rounds": len(round_numbers),
        "healthy_rounds": len(healthy_numbers),
        "failed_rounds": len(failed_numbers),
        "us_rounds": us_rounds,
        "accepted_by_round": {str(k): v for k, v
                              in sorted(accepted_by_round.items())},
        "dry_trailing_rounds": dry_trailing,
        "min_finding_rounds_before_exhaustion": min_rounds,
        "dry_rounds_before_exhaustion": dry_needed,
        "min_us_rounds_before_exhaustion": min_us_rounds,
        "verdict": verdict,
    }

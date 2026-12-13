"""Learner: makes the bot better over time, without ever learning anything unsafe on its own.

Learned automatically (it can only repeat what already worked, or reuse your own words):
- site playbooks: on a site where an application went through, the buttons that moved it forward are
  remembered and pressed directly next time (no guessing, no Claude call)
- your answers to questions (already saved as "Extra questions" on My details)

Proposed for you to approve (never applied by itself):
- questions that keep stopping applications: answer once, used everywhere after
- writing style rules drawn from your edits to cover letters

Every failure leaves a snapshot of the page in data/replays. "Re-test saved failures" fills each snapshot again
with today's rules and answers, offline, and shows which would now get further, so a fix is proven on real
pages before you rely on it.
"""
import json
import re
import threading
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from . import store

REPLAYS = store.DATA / "replays"
_lock = threading.Lock()
CLICKS = []   # buttons pressed on company sites during the current application (filled by common.py)


def _norm(t):
    return re.sub(r"\s+", " ", re.sub(r"[^\w& ]", " ", (t or "").lower())).strip()


# ── site playbooks ───────────────────────────────────────────

def playbook(host):
    return (store._read("playbooks.json", {}).get(host) or {})


def playbook_choice(host, buttons):
    """A button on this page that moved an application forward on this site before. Returns (index, final) or None."""
    known = playbook(host).get("buttons") or {}
    best = None
    for i, b in enumerate(buttons or []):
        k = known.get(_norm(b))
        if k and (best is None or k.get("wins", 0) > best[2]):
            best = (i, bool(k.get("final")), k.get("wins", 0))
    return (best[0], best[1]) if best else None


def record_route(host, clicks):
    """An application on this site went through: remember the buttons that got it there."""
    if not host or not clicks:
        return
    with store._lock:
        data = store._read("playbooks.json", {})
        pb = data.setdefault(host, {"buttons": {}, "applied": 0})
        for c in clicks:
            k = _norm(c.get("text"))
            if not k:
                continue
            e = pb["buttons"].setdefault(k, {"text": c.get("text"), "final": bool(c.get("final")), "wins": 0})
            e["wins"] += 1
        pb["applied"] = pb.get("applied", 0) + 1
        pb["updated"] = date.today().isoformat()
        store._write("playbooks.json", data)


# ── replay snapshots ─────────────────────────────────────────

def save_snapshot(job, page, unanswered, fill_log, error_class, keep=25):
    """Keep the page an application stopped on, to re-test fixes against later."""
    try:
        html = page.content()
        host = re.sub(r"[^\w.-]", "_", (page.url.split("/")[2] if "//" in page.url else "site"))[:80]
    except Exception:
        return None
    d = REPLAYS / host
    d.mkdir(parents=True, exist_ok=True)
    stem = f"{datetime.now():%Y%m%d-%H%M%S}-{re.sub(r'[^A-Za-z0-9_-]', '', job['id'])[:30]}"
    (d / f"{stem}.html").write_text(html, encoding="utf-8")
    (d / f"{stem}.json").write_text(json.dumps({
        "job": {k: job.get(k) for k in ("id", "title", "company", "url", "portal")},
        "url": page.url, "unanswered": unanswered, "fill_log": fill_log, "error_class": error_class,
        "at": datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False, indent=1), encoding="utf-8")
    for old in sorted(d.glob("*.html"))[:-keep]:   # keep the newest per site
        old.unlink(missing_ok=True)
        old.with_suffix(".json").unlink(missing_ok=True)
    return d / f"{stem}.html"


def snapshots():
    out = []
    for meta in sorted(REPLAYS.glob("*/*.json")):
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
        except ValueError:
            continue
        m["file"] = str(meta.with_suffix(".html"))
        out.append(m)
    return out


_SCRIPT = re.compile(r"<script\b.*?</script\s*>", re.I | re.S)


def replay(context, profile, log=print):
    """Fill every saved snapshot again, offline, with today's rules and saved answers (no Claude, no network).
    Returns a summary and writes data/replay_results.json."""
    from . import answerer, formfill
    results = []
    was_disabled = answerer._disabled
    answerer._disabled = True   # deterministic: only rules + your saved answers
    page = context.new_page()
    try:
        page.route("**/*", lambda route: route.abort() if not route.request.url.startswith("data:") else route.continue_())
        for m in snapshots():
            html_file = Path(m["file"])
            if not html_file.exists():
                continue
            before = [q for q in m.get("unanswered") or []]
            try:
                # the page as it was, frozen: the site's own scripts would redraw it while it's being filled
                html = _SCRIPT.sub("", html_file.read_text(encoding="utf-8"))
                page.set_content(html, wait_until="domcontentloaded", timeout=15000)
                now = formfill.fill_fields(page, profile, m.get("job"), log=lambda *_: None)
            except Exception as e:
                results.append({"file": html_file.name, "job": m.get("job", {}).get("title"), "error": str(e)[:120]})
                continue
            fixed = [q for q in before if q not in now and not re.search(r"robot|captcha|stuck|paused|sign", q, re.I)]
            results.append({"file": html_file.name, "site": html_file.parent.name, "job": m.get("job", {}).get("title"),
                             "before": len(before), "now": len(now), "fixed": fixed, "still": now[:8]})
    finally:
        answerer._disabled = was_disabled
        try:
            page.close()
        except Exception:
            pass
    summary = {"at": datetime.now().isoformat(timespec="seconds"), "snapshots": len(results),
               "improved": sum(1 for r in results if r.get("fixed")), "results": results}
    store._write("replay_results.json", summary)
    log(f"Re-tested {summary['snapshots']} saved failures: {summary['improved']} would now get further.")
    return summary


# ── proposals ────────────────────────────────────────────────

def repeat_questions(min_jobs=2):
    """Questions that stopped two or more applications and still have no answer."""
    from .formfill import answer_for, qkey
    prof = store.get_profile()
    seen = {}
    sources = [(j["id"], j.get("unanswered") or []) for j in store.get_jobs() if j.get("status") == "needs_input"]
    sources += [((m.get("job") or {}).get("id"), m.get("unanswered") or []) for m in snapshots()]
    for jid, qs in sources:
        for q in qs:
            if len(q) > 160 or re.search(r"robot|captcha|stuck|paused|sign ?in|account|email|finish it|"
                                         r"the app|sending|couldn|error", q, re.I):
                continue
            k = qkey(q)
            seen.setdefault(k, {"question": q.rstrip(" *"), "jobs": set()})["jobs"].add(jid)
    out = [{"question": v["question"], "jobs": len(v["jobs"])} for v in seen.values()
           if len(v["jobs"]) >= min_jobs and not answer_for(v["question"], prof)]
    return sorted(out, key=lambda x: -x["jobs"])[:20]


def record_edit(job_id, before, after):
    """You edited a cover letter: keep the before/after pair for style learning."""
    if (before or "").strip() == (after or "").strip():
        return
    with _lock:
        with (store.DATA / "edits.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"job": job_id, "at": datetime.now().isoformat(timespec="seconds"),
                                "before": before, "after": after}, ensure_ascii=False) + "\n")


def _edits():
    p = store.DATA / "edits.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


STYLE_SYSTEM = """You compare cover letters before and after the applicant edited them by hand.
Work out what the applicant consistently changes, as short instructions a writer could follow next time
(e.g. "Don't open with the company's mission", "Mention the 450-test regression suite early",
"Keep it under 250 words"). Only include patterns that show up in more than one edit or are unmistakable.
Never include facts about the applicant that aren't in the letters. 1-5 rules."""
STYLE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["rules"],
                "properties": {"rules": {"type": "array", "items": {"type": "string"}}}}


def propose_style_rules(log=print, min_edits=2):
    """Ask Claude for writing rules from your letter edits; they become proposals for you to approve."""
    from . import answerer
    st = store._read("style.json", {"rules": [], "proposals": [], "edits_seen": 0})
    edits = _edits()
    new = edits[st.get("edits_seen", 0):]
    if len(new) < min_edits or not answerer.available():
        return []
    try:
        import anthropic
        ask = "\n\n".join(f"<edit>\n<before>\n{e['before'][:4000]}\n</before>\n<after>\n{e['after'][:4000]}\n</after>\n</edit>"
                          for e in new[-6:])
        msg = anthropic.Anthropic().messages.create(
            model=answerer.MODEL, max_tokens=2000, system=STYLE_SYSTEM,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": STYLE_SCHEMA}},
            messages=[{"role": "user", "content": ask}])
        rules = json.loads(next(b.text for b in msg.content if b.type == "text")).get("rules", [])
    except Exception as e:
        log(f"Learner: couldn't learn from your edits ({e.__class__.__name__})")
        return []
    have = {_norm(r) for r in st.get("rules", []) + [p["text"] for p in st.get("proposals", [])]}
    added = [{"text": r.strip(), "at": date.today().isoformat()} for r in rules if r.strip() and _norm(r) not in have]
    st.setdefault("proposals", []).extend(added)
    st["edits_seen"] = len(edits)
    store._write("style.json", st)
    if added:
        log(f"Learner: {len(added)} writing rule(s) suggested from your edits — see Stats → Improvements.")
    return added


def decide_style(text, approve):
    st = store._read("style.json", {"rules": [], "proposals": [], "edits_seen": 0})
    st["proposals"] = [p for p in st.get("proposals", []) if p["text"] != text]
    if approve and text not in st.get("rules", []):
        st.setdefault("rules", []).append(text)
    store._write("style.json", st)
    return st


def style_rules():
    return store._read("style.json", {}).get("rules", [])


def remove_style_rule(text):
    st = store._read("style.json", {"rules": []})
    st["rules"] = [r for r in st.get("rules", []) if r != text]
    store._write("style.json", st)


# ── stats ────────────────────────────────────────────────────

def stats(days=30):
    from . import orchestrator as orch
    since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    ev = [e for e in orch.events(limit=20000) if e.get("at", "") >= since]
    jobs = store.get_jobs()
    hist = store._read("applied_history.json", {})
    outcomes = store._read("outcomes.json", {})
    asked = {e["job"] for e in ev if e.get("to") == "needs_input"}
    held = {e["job"] for e in ev if e.get("agent") == "verifier" and e.get("to") == "hold"}
    sent = [e for e in ev if e.get("agent") == "submitter" and e.get("to") == "applied"]
    auto = [e for e in sent if e.get("auto")]
    zero_touch = [e for e in auto if e["job"] not in asked]
    fails = Counter((e.get("site") or "?", e.get("error_class")) for e in ev
                    if e.get("agent") == "orchestrator" and e.get("error_class"))
    by_class = Counter(e.get("error_class") for e in ev if e.get("agent") == "orchestrator" and e.get("error_class"))
    applied_ids = {j["id"] for j in jobs if j.get("status") == "applied"} | set(hist)
    fit = {j["id"]: j.get("fit_score") for j in jobs if j.get("fit_score") is not None}
    bands = {}
    for jid, o in outcomes.items():
        f = fit.get(jid, (hist.get(jid) or {}).get("fit_score"))
        band = "unscreened" if f is None else ("70-100" if f >= 70 else "40-69" if f >= 40 else "0-39")
        b = bands.setdefault(band, {"applied": 0, "interview": 0, "declined": 0})
        b["applied"] += 1
        if o.get("outcome") == "interview":
            b["interview"] += 1
        elif o.get("outcome") == "declined":
            b["declined"] += 1
    outcome_counts = Counter(o.get("outcome") for o in outcomes.values())
    return {
        "days": days,
        "sent": len(sent), "sent_by_bot": len(auto), "zero_touch": len(zero_touch),
        "zero_touch_rate": round(100 * len(zero_touch) / len(sent)) if sent else None,
        "questions_asked": sum(1 for e in ev if e.get("to") == "needs_input"),
        "jobs_that_asked": len(asked),
        "verifier_holds": len(held),
        "screened_out": sum(1 for e in ev if e.get("agent") == "screener" and e.get("to") == "skip"),
        "failures_by_class": dict(by_class),
        "failures_by_site": [{"site": s, "class": c, "count": n} for (s, c), n in fails.most_common(15)],
        "total_applied_ever": len(applied_ids),
        "outcomes": dict(outcome_counts),
        "by_fit": bands,
        "playbook_sites": len(store._read("playbooks.json", {})),
        "snapshots": len(snapshots()),
    }

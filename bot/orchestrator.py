"""The Orchestrator's rules: plain code, no AI.

- an events log of every state change (data/events.jsonl) that the Learner and you can read
- error classes, each with one rule (retry / ask you / pause the site / park)
- circuit breakers: a site that keeps failing or blocks the bot is paused for 24 hours
- pacing for Autopilot submissions, and Autopilot switching itself off when too much fails
"""
import json
import random
import re
import threading
import time
import traceback
from datetime import datetime, timedelta
from urllib.parse import urlparse

from . import store

_lock = threading.Lock()
EVENTS = store.DATA / "events.jsonl"
ERRORS = store.DATA / "errors"

# ── events log ───────────────────────────────────────────────


def event(job_id, agent, to, reason="", **extra):
    """One line per thing that happened to a job."""
    rec = {"at": datetime.now().isoformat(timespec="seconds"), "job": job_id, "agent": agent, "to": to,
           "reason": str(reason)[:300]}
    rec.update({k: v for k, v in extra.items() if v not in (None, "", [], {})})
    with _lock:
        with EVENTS.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def events(job_id=None, limit=500):
    if not EVENTS.exists():
        return []
    out = []
    with _lock:
        lines = EVENTS.read_text(encoding="utf-8").splitlines()
    for line in reversed(lines):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if job_id is None or e.get("job") == job_id:
            out.append(e)
            if len(out) >= limit:
                break
    return list(reversed(out))


# ── error classes ────────────────────────────────────────────

TRANSIENT = "transient"      # retry with growing waits
SITE_CHANGED = "site_changed"  # page not understood: park with "Finish it myself"
DATA_GAP = "data_gap"        # a question only you can answer: ask once, remember
AUTH = "auth"                # sign-in / account / email verification
BLOCKED = "blocked"          # CAPTCHA, bot wall, rate limit: never bypassed, site paused
CLOSED = "closed"            # job expired
BUG = "bug"                  # an exception in our own code
AI_DOWN = "ai_unavailable"   # Claude key wrong / no credit / overloaded

_BLOCKED_RX = re.compile(r"captcha|are you (a )?(human|robot)|not a robot|unusual (activity|traffic)|"
                         r"checking your (connection|browser)|access denied|too many requests|rate limit|"
                         r"temporarily blocked|\b(403|429)\b", re.I)
_TRANSIENT_RX = re.compile(r"timeout|timed out|net::|ERR_|interrupted by another navigation|"
                           r"target (page|context|closed)|connection (reset|refused|closed)|"
                           r"execution context was destroyed|page\.goto", re.I)
_AUTH_RX = re.compile(r"not signed in|sign ?in|log ?in|password|account|verif(y|ication)|activate", re.I)
_AI_RX = re.compile(r"ANTHROPIC|claude rejected|\b401\b|credit balance|overloaded", re.I)
_SITE_RX = re.compile(r"stuck|couldn't (find|see)|no apply button|no buttons|didn't move|same page|"
                      r"finish it myself", re.I)


def classify(status, unanswered, exc=None):
    """Which error class a finished attempt belongs to (None = it worked or is waiting for your review)."""
    if status in ("applied", "ready_for_review"):
        return None
    text = " ".join(unanswered or []) + " " + (f"{exc.__class__.__name__}: {exc}" if exc else "")
    if status == "skipped":
        return CLOSED
    if _BLOCKED_RX.search(text):
        return BLOCKED
    if exc is not None:
        name = exc.__class__.__name__
        if "Timeout" in name or _TRANSIENT_RX.search(text):
            return TRANSIENT
        if name in ("TargetClosedError", "Error") and _TRANSIENT_RX.search(text):
            return TRANSIENT
        return BUG
    if _AI_RX.search(text):
        return AI_DOWN
    if _TRANSIENT_RX.search(text):
        return TRANSIENT
    if status == "needs_input":
        if _SITE_RX.search(text):
            return SITE_CHANGED
        if _AUTH_RX.search(text):
            return AUTH
        return DATA_GAP
    if _AUTH_RX.search(text):
        return AUTH
    return SITE_CHANGED


RETRY_WAITS = (5, 30, 120)   # seconds before the 1st, 2nd, 3rd retry of a transient error


def save_bug(job_id, exc, page=None):
    """Keep what's needed to fix a crash: the stack trace, the page and a screenshot."""
    d = ERRORS / f"{datetime.now():%Y%m%d-%H%M%S}-{re.sub(r'[^A-Za-z0-9_-]', '', job_id)[:40]}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "trace.txt").write_text("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
                                 encoding="utf-8")
    if page is not None:
        try:
            (d / "page.html").write_text(page.content(), encoding="utf-8")
            page.screenshot(path=str(d / "page.png"), full_page=True)
        except Exception:
            pass
    return d


# ── circuit breakers ─────────────────────────────────────────

FAILS_TO_TRIP = 3
PAUSE = timedelta(hours=24)


def host_of(url):
    return (urlparse(url or "").hostname or "").lower().removeprefix("www.")


def _breakers():
    return store._read("circuit.json", {})


def site_paused(host):
    """When a site is paused, the time it re-opens (ISO string); else None."""
    b = _breakers().get(host) or {}
    until = b.get("paused_until")
    if until and until > datetime.now().isoformat(timespec="seconds"):
        return until
    return None


def record_site(host, ok, error_class=None):
    """Count failures in a row per site; trip the breaker on 3, or at once when the site blocks the bot.
    Returns the pause end time if this call paused the site."""
    if not host or error_class in (DATA_GAP, CLOSED, AI_DOWN):
        return None  # not the site's fault
    with store._lock:
        data = store._read("circuit.json", {})
        b = data.setdefault(host, {"fails": 0})
        tripped = None
        if ok:
            b.update(fails=0, paused_until=None)
        else:
            b["fails"] = b.get("fails", 0) + 1
            b["last_error"] = error_class
            if error_class == BLOCKED or b["fails"] >= FAILS_TO_TRIP:
                tripped = (datetime.now() + PAUSE).isoformat(timespec="seconds")
                b.update(paused_until=tripped, fails=0)
        store._write("circuit.json", data)
    return tripped


def reopen_site(host):
    with store._lock:
        data = store._read("circuit.json", {})
        data.pop(host, None)
        store._write("circuit.json", data)


def paused_sites():
    now = datetime.now().isoformat(timespec="seconds")
    return {h: b for h, b in _breakers().items() if (b.get("paused_until") or "") > now}


# ── Autopilot pacing and health ──────────────────────────────

MIN_GAP, MAX_GAP = 120, 360        # seconds between Autopilot submissions (2-6 minutes)


def next_gap():
    return random.randint(MIN_GAP, MAX_GAP)


def quiet_now(settings, now=None):
    """No Autopilot applying during quiet hours (default 23:00-07:00)."""
    now = now or datetime.now()
    try:
        start, end = (int(x) for x in str(settings.get("quiet_hours", "23-7")).split("-"))
    except ValueError:
        start, end = 23, 7
    h = now.hour
    return (start <= h or h < end) if start > end else (start <= h < end)


def autopilot_healthy(window=10, max_fail_share=0.5):
    """False when more than half of the last 10 Autopilot attempts failed (not counting questions for you)."""
    recent = [e for e in events(limit=2000) if e.get("agent") == "orchestrator" and e.get("autopilot")
              and e.get("to") in ("applied", "ready_for_review", "error", "blocked")][-window:]
    if len(recent) < window:
        return True
    fails = sum(1 for e in recent if e["to"] in ("error", "blocked"))
    return fails / len(recent) <= max_fail_share


def wait_until(ts):
    """Sleep until a unix time (used by the Autopilot thread, never by the browser thread)."""
    while time.time() < ts:
        time.sleep(min(5, max(0.1, ts - time.time())))

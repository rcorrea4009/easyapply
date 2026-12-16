"""Tiny JSON-file storage for profile, settings, jobs and the application log."""
import json
import re
import threading
from datetime import date
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
DATA.mkdir(exist_ok=True)
_lock = threading.Lock()

DEFAULT_PROFILE = {
    "first_name": "",
    "last_name": "",
    "email": "",
    "phone": "",
    "city": "",
    "postcode": "",
    "country": "Australia",
    "linkedin_url": "",
    "website": "",
    "resume_path": "",
    # Paste your full CV here too (or instead of a file) - it's the only source of facts for tailored CVs
    "master_cv_text": "",
    "headline": "",
    "summary": "",
    "cover_letter": (
        "Dear Hiring Manager,\n\nI am excited to apply for the {job_title} role at {company}. "
        "...\n\nKind regards,\n{first_name} {last_name}"
    ),
    "years_experience": "3",
    "salary_expectation": "",
    "notice_period": "2 weeks",
    "work_rights": "Yes",
    "requires_sponsorship": "No",
    "drivers_licence": "Yes",
    "willing_to_relocate": "No",
    # ── Facts about you (asked once, on the My details tab). Empty = "ask me" ──
    "citizenship": "",          # Australian citizen / New Zealand citizen / Permanent resident / Temporary visa
    "security_clearance": "",   # None / Baseline / NV1 / NV2 / PV
    "wwcc": "",                 # Working With Children Check: Yes / No
    "previous_employers": "",   # comma separated, e.g. "Telstra, Woolworths"
    "highest_education": "",
    "criminal_record": "",      # No / Yes (only you set this)
    "gender": "",               # identity answers: only ever what you choose here
    "indigenous": "",
    "disability": "",
    # Extra question -> answer pairs. If a question contains `match`, `answer` is used.
    "custom_answers": [],
}

DEFAULT_SETTINGS = {
    "keywords": "",
    "locations": ["Sydney NSW"],
    "portals": {"seek": True, "linkedin": True},
    "easy_apply_only": False,
    "auto_submit": False,
    "background": True,
    "tailor_docs": True,
    "max_per_day": 25,
    "pages_per_search": 2,
    # Autopilot: search and apply by itself at these times, sending only what the Verifier approves
    "autopilot": False,
    "autopilot_times": "09:00, 14:00",
    "quiet_hours": "23-7",
    # Screener: skip clear mismatches before applying
    "screen_jobs": True,
    "min_salary": "",
    "dealbreakers": "",
    # Inbox agent: read emails about your applications every 2 hours (needs EMAIL_* in .env)
    "email_check": True,
}


def _read(name, default):
    p = DATA / name
    if not p.exists():
        return json.loads(json.dumps(default))
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return json.loads(json.dumps(default))
    if isinstance(default, dict):
        merged = json.loads(json.dumps(default))
        merged.update(data)
        return merged
    return data


def _write(name, data):
    p = DATA / name
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def clean_path(p):
    """Turn 'file:///C:/Users/me/CV.pdf' or '"C:\\...\\CV.pdf"' into a normal file path."""
    from urllib.parse import unquote
    p = (p or "").strip().strip('"').strip("'")
    if p.lower().startswith("file:"):
        p = unquote(re.sub(r"^file:/*", "", p, flags=re.I))
        if not re.match(r"^[A-Za-z]:", p):
            p = "/" + p
    return p


def get_profile():
    with _lock:
        prof = _read("profile.json", DEFAULT_PROFILE)
    prof["resume_path"] = clean_path(prof.get("resume_path"))
    return prof


def save_profile(data):
    with _lock:
        cur = _read("profile.json", DEFAULT_PROFILE)
        cur.update({k: v for k, v in data.items() if k in DEFAULT_PROFILE})
        cur["resume_path"] = clean_path(cur.get("resume_path"))
        _write("profile.json", cur)
        return cur


def get_settings():
    with _lock:
        return _read("settings.json", DEFAULT_SETTINGS)


def save_settings(data):
    with _lock:
        cur = _read("settings.json", DEFAULT_SETTINGS)
        cur.update({k: v for k, v in data.items() if k in DEFAULT_SETTINGS})
        _write("settings.json", cur)
        return cur


def get_jobs():
    with _lock:
        return _read("jobs.json", [])


def prune_jobs():
    """Take jobs off the list for good:
    - applied to before today -> applied_history.json
    - skipped                 -> skipped_jobs.json
    Both files are kept so a later search doesn't add the same job again."""
    today = date.today().isoformat()
    keep = ("title", "company", "location", "portal", "url")
    with _lock:
        jobs = _read("jobs.json", [])
        old = [j for j in jobs if j.get("status") == "applied" and (j.get("applied_on") or today) < today]
        skipped = [j for j in jobs if j.get("status") == "skipped"]
        if not old and not skipped:
            return 0
        if old:
            history = _read("applied_history.json", {})
            for j in old:
                history[j["id"]] = dict({k: j.get(k, "") for k in keep}, applied_on=j.get("applied_on", ""))
            _write("applied_history.json", history)
        if skipped:
            gone = _read("skipped_jobs.json", {})
            for j in skipped:
                gone[j["id"]] = dict({k: j.get(k, "") for k in keep}, skipped_on=today)
            _write("skipped_jobs.json", gone)
        _write("jobs.json", [j for j in jobs if j not in old and j not in skipped])
        return len(old) + len(skipped)


def upsert_jobs(new_jobs):
    """Add newly found jobs; keep status of ones we already know; leave out ones applied to earlier or skipped."""
    with _lock:
        jobs = _read("jobs.json", [])
        known = {j["id"]: j for j in jobs}
        history = {**_read("applied_history.json", {}), **_read("skipped_jobs.json", {})}
        added = 0
        for j in new_jobs:
            if j["id"] in history:
                continue
            if j["id"] in known:
                for k in ("title", "company", "location", "easy_apply"):
                    if j.get(k):
                        known[j["id"]][k] = j[k]
            else:
                j.setdefault("status", "new")
                jobs.append(j)
                known[j["id"]] = j
                added += 1
        _write("jobs.json", jobs)
        return added


def update_job(job_id, **fields):
    with _lock:
        jobs = _read("jobs.json", [])
        for j in jobs:
            if j["id"] == job_id:
                j.update(fields)
        _write("jobs.json", jobs)


def clear_jobs(keep_applied=True):
    with _lock:
        jobs = _read("jobs.json", [])
        if keep_applied:
            jobs = [j for j in jobs if j.get("status") in ("applied", "ready_for_review")]
        else:
            jobs = []
        _write("jobs.json", jobs)


def applied_today():
    today = date.today().isoformat()
    return sum(1 for j in get_jobs() if j.get("status") == "applied" and j.get("applied_on") == today)

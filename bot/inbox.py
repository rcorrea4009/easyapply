"""Inbox agent: reads the emails about your applications and keeps the Jobs list up to date.

Read-only: it connects with IMAP in read-only mode and fetches with BODY.PEEK, so nothing is marked read,
moved, deleted or sent. It only reads emails that look like they're about job applications (from SEEK,
LinkedIn, application websites, or a company you applied to). Your login stays in .env on your computer.

Each email becomes one of: received, viewed, declined, interview, assessment, offer, verification, other.
- received / viewed      -> the job is marked confirmed
- declined               -> outcome recorded; the Learner works out what to emphasise next time
- interview / assessment / offer -> outcome recorded and shown to you straight away
- verification           -> the link is opened (only if it's on that job's own website) and the job retried
"""
import email
import email.header
import email.utils
import html as htmlmod
import imaplib
import json
import os
import re
from datetime import datetime, timedelta

from . import store

KINDS = ("received", "viewed", "declined", "interview", "assessment", "offer", "verification", "other")

_JOB_SENDERS = re.compile(r"seek\.com|seek\.co\.nz|linkedin\.com|myworkday|workday\.com|greenhouse|lever\.co|"
                          r"smartrecruiters|pageuppeople|pageup|successfactors|jobadder|livehire|bamboohr|"
                          r"workable|jobvite|icims|taleo|teamtailor|recruitee|ashbyhq|applytojob|"
                          r"elmotalent|scouttalent|bigredsky|cornerstone", re.I)
_JOB_SUBJECT = re.compile(r"applica|applying|applied|candida|interview|your (role|position)|position|"
                          r"opportunit|recruit|vacanc|verify|verification|confirm your email|activate your account|"
                          r"thank you for (your )?interest|unsuccessful|regret|assessment|next steps|offer", re.I)


def configured():
    return bool(os.getenv("EMAIL_ADDRESS", "").strip() and os.getenv("EMAIL_APP_PASSWORD", "").strip())


def _host():
    h = os.getenv("EMAIL_IMAP_HOST", "").strip()
    if h:
        return h
    dom = os.getenv("EMAIL_ADDRESS", "").split("@")[-1].lower()
    return {"gmail.com": "imap.gmail.com", "googlemail.com": "imap.gmail.com", "outlook.com": "outlook.office365.com",
            "hotmail.com": "outlook.office365.com", "live.com": "outlook.office365.com",
            "yahoo.com": "imap.mail.yahoo.com", "icloud.com": "imap.mail.me.com"}.get(dom, "imap." + dom)


def _dec(v):
    try:
        return str(email.header.make_header(email.header.decode_header(v or "")))
    except Exception:
        return v or ""


def _text(msg):
    """Plain text of an email (HTML turned into text), plus the links in it."""
    plain, htm = [], []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        ctype = part.get_content_type()
        if part.get_filename():
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            txt = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue
        (plain if ctype == "text/plain" else htm if ctype == "text/html" else []).append(txt)
    raw_html = "\n".join(htm)
    links = re.findall(r"""href=["'](https?://[^"'\s>]+)""", raw_html, re.I)
    body = "\n".join(plain)
    if not body.strip() and raw_html:
        body = re.sub(r"<(script|style)\b.*?</\1>", " ", raw_html, flags=re.I | re.S)
        body = htmlmod.unescape(re.sub(r"<[^>]+>", " ", body))
    links += re.findall(r"https?://[^\s<>\"')]+", body)
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\n\s*\n+", "\n\n", body)).strip(), list(dict.fromkeys(links))


def fetch(since_days=45, limit=300, log=print):
    """Recruitment-looking emails since the last check (read-only). Returns a list of dicts."""
    state = store._read("inbox.json", {})
    since = state.get("last_check")
    since_dt = datetime.fromisoformat(since) - timedelta(days=1) if since else datetime.now() - timedelta(days=since_days)
    companies = {_norm_co(j.get("company")) for j in _applied_jobs() if j.get("company")} - {""}
    box = imaplib.IMAP4_SSL(_host(), timeout=60)
    out = []
    try:
        box.login(os.getenv("EMAIL_ADDRESS").strip(), os.getenv("EMAIL_APP_PASSWORD").strip().replace(" ", ""))
        box.select("INBOX", readonly=True)                       # read-only: nothing is changed
        typ, data = box.search(None, "SINCE", since_dt.strftime("%d-%b-%Y"))
        ids = (data[0] or b"").split()[-limit:]
        seen = set(state.get("seen_ids", []))
        for i in reversed(ids):
            typ, hd = box.fetch(i, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)])")
            if not hd or not isinstance(hd[0], tuple):
                continue
            h = email.message_from_bytes(hd[0][1])
            mid = (h.get("Message-ID") or "").strip() or f"{h.get('Date')}|{h.get('Subject')}"
            if mid in seen:
                continue
            frm, subj = _dec(h.get("From")), _dec(h.get("Subject"))
            hay = (frm + " " + subj).lower()
            if not (_JOB_SENDERS.search(frm) or _JOB_SUBJECT.search(subj) or any(c and c in hay for c in companies)):
                continue
            typ, full = box.fetch(i, "(BODY.PEEK[])")
            if not full or not isinstance(full[0], tuple):
                continue
            msg = email.message_from_bytes(full[0][1])
            body, links = _text(msg)
            try:
                when = email.utils.parsedate_to_datetime(h.get("Date")).isoformat(timespec="seconds")
            except Exception:
                when = ""
            out.append({"id": mid, "from": frm, "subject": subj, "date": when, "body": body[:12000], "links": links[:60]})
    finally:
        try:
            box.logout()
        except Exception:
            pass
    log(f"Inbox: {len(out)} new email(s) about applications.")
    return out


# ── classify ─────────────────────────────────────────────────

_RULES = [
    ("verification", r"verify your (email|account)|confirm your email|activate your account|email verification|"
                     r"verification (code|link)"),
    ("offer", r"pleased to offer you|offer of employment|letter of offer|employment offer"),
    ("interview", r"invite you to (an |a )?(interview|chat|call|meet)|interview (invitation|request)|"
                  r"schedule (an |a |your )?(interview|call|chat|phone screen)|book (an |a )?(interview|time)|"
                  r"would like to (meet|speak|talk|interview)"),
    ("assessment", r"(online|skills|technical|psychometric|cognitive) (assessment|test)|complete (the|an|a|your) "
                   r"(assessment|test|questionnaire)|coding (challenge|test)|video interview"),
    ("declined", r"unfortunately|not (been )?successful|unsuccessful|not (be )?(progress|moving forward)|"
                 r"decided (not )?to (proceed|progress|move forward) with other|other candidates|regret to"),
    ("viewed", r"(employer|recruiter|hirer) (has )?viewed your application|your application (was|has been) viewed"),
    ("received", r"(thank you|thanks) for (your )?(applying|application)|application (has been |was )?"
                 r"(received|submitted|sent)|we(\'| ha)ve received your application|successfully applied"),
]

SYSTEM = """You sort emails a job seeker received about their job applications.
For each email give:
- kind: received (application received/sent confirmation), viewed (employer viewed it), declined (rejection),
  interview (invitation to interview or a call), assessment (a test or questionnaire to complete),
  offer (job offer), verification (confirm email / activate account for a careers site), or other
  (job alerts, newsletters, marketing, anything else).
- company and job_title as the email states them ("" if not stated).
- reason_given: for a rejection, the reason the email actually gives, quoted briefly; "" if it gives none
  (most don't). Never invent a reason.
- verification_link: for verification emails, the link to click (copied exactly from the links given), else ""."""

SCHEMA = {"type": "object", "additionalProperties": False,
          "required": ["kind", "company", "job_title", "reason_given", "verification_link"],
          "properties": {"kind": {"type": "string", "enum": list(KINDS)}, "company": {"type": "string"},
                         "job_title": {"type": "string"}, "reason_given": {"type": "string"},
                         "verification_link": {"type": "string"}}}


def classify_rules(mail):
    t = (mail["subject"] + "\n" + mail["body"][:4000]).lower()
    kind = next((k for k, rx in _RULES if re.search(rx, t)), "other")
    link = ""
    if kind == "verification":
        link = next((u for u in mail["links"] if re.search(r"verif|confirm|activat|token|validate", u, re.I)), "")
    return {"kind": kind, "company": "", "job_title": "", "reason_given": "", "verification_link": link, "by": "rules"}


def classify(mail, log=print):
    from . import answerer
    if not answerer.available():
        return classify_rules(mail)
    try:
        import anthropic
        ask = (f"From: {mail['from']}\nSubject: {mail['subject']}\nDate: {mail['date']}\n\n{mail['body'][:8000]}\n\n"
               "Links in the email:\n" + "\n".join(mail["links"][:40]))
        msg = anthropic.Anthropic().messages.create(
            model=answerer.MODEL, max_tokens=1500, system=SYSTEM,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": ask}])
        data = json.loads(next(b.text for b in msg.content if b.type == "text"))
        if data.get("verification_link") and data["verification_link"] not in mail["links"]:
            data["verification_link"] = ""   # only ever a link that's really in the email
        data["by"] = "claude"
        return data
    except Exception as e:
        log(f"Inbox: Claude couldn't sort an email ({e.__class__.__name__}) — using simple rules")
        return classify_rules(mail)


# ── match to a job ───────────────────────────────────────────

_CO_NOISE = r"\b(pty|ltd|limited|inc|group|australia|aust|nz|new zealand|holdings|careers|jobs|recruitment|the)\b"


def _norm_co(s):
    return re.sub(r"\s+", " ", re.sub(_CO_NOISE, " ", re.sub(r"[^\w ]", " ", (s or "").lower()))).strip()


def _applied_jobs():
    jobs = [j for j in store.get_jobs() if j.get("status") in ("applied", "needs_input", "blocked", "ready_for_review")]
    hist = [dict(v, id=k, status="applied") for k, v in store._read("applied_history.json", {}).items()]
    return jobs + hist


def match_job(mail, info):
    """The job this email is about, or None. Company must match; the title decides between several."""
    hay = _norm_co(" ".join([mail["from"], mail["subject"], mail["body"][:3000], info.get("company", "")]))
    title_hay = (mail["subject"] + " " + mail["body"][:3000] + " " + info.get("job_title", "")).lower()
    best, best_score = None, 0
    for j in _applied_jobs():
        co = _norm_co(j.get("company"))
        if not co or not re.search(rf"\b{re.escape(co)}\b", hay):
            continue
        words = [w for w in re.findall(r"[a-z0-9]+", (j.get("title") or "").lower()) if len(w) > 2]
        title_hits = sum(1 for w in words if re.search(rf"\b{re.escape(w)}\b", title_hay))
        score = 10 + (title_hits / len(words) * 10 if words else 0)
        if j.get("status") == "applied":
            score += 1
        if score > best_score:
            best, best_score = j, score
    return best


def _same_site(link, job):
    """A verification link is only opened when it's on the website the job's application is on."""
    from .orchestrator import host_of
    lh, jh = host_of(link), (job.get("site_host") or host_of(job.get("url")))
    if not lh or not jh:
        return False
    base = lambda h: ".".join(h.split(".")[-3:]) if re.search(r"\.(com|co|org|gov|net)\.[a-z]{2}$", h) else ".".join(h.split(".")[-2:])
    return lh == jh or base(lh) == base(jh)


# ── act on it ────────────────────────────────────────────────

def process(mails, log=print):
    """Sort each email, match it to a job, record the outcome. Returns actions for the worker
    (verification links to open, declined jobs to learn from)."""
    from . import orchestrator as orch
    state = store._read("inbox.json", {})
    outcomes = store._read("outcomes.json", {})
    actions = {"verify": [], "learn": [], "news": []}
    rank = {"received": 1, "viewed": 2, "assessment": 3, "interview": 4, "declined": 5, "offer": 6}
    for m in mails:
        info = classify(m, log=log)
        job = match_job(m, info)
        rec = {"at": m["date"], "kind": info["kind"], "subject": m["subject"][:200], "from": m["from"][:120],
               "job": job["id"] if job else None, "company": info.get("company") or (job or {}).get("company", ""),
               "title": info.get("job_title") or (job or {}).get("title", "")}
        state.setdefault("log", []).append(rec)
        state.setdefault("seen_ids", []).append(m["id"])
        if not job or info["kind"] == "other":
            continue
        jid = job["id"]
        orch.event(jid, "inbox", info["kind"], m["subject"][:200])
        if info["kind"] in ("received", "viewed"):
            store.update_job(jid, submit_proof="email_confirmation", email_confirmed=True)
        if info["kind"] == "verification":
            link = info.get("verification_link")
            if link and _same_site(link, job):
                actions["verify"].append({"job": jid, "link": link})
            elif link:
                log(f"Inbox: a verification link for {job.get('company')} points to a different website — not opening it.")
        if info["kind"] in rank and info["kind"] not in ("received",):
            cur = outcomes.get(jid, {})
            if rank[info["kind"]] >= rank.get(cur.get("outcome"), 0) or info["kind"] == "declined":
                outcomes[jid] = {"outcome": info["kind"], "at": m["date"], "subject": m["subject"][:200],
                                 "reason_given": info.get("reason_given", ""), "company": job.get("company"),
                                 "title": job.get("title"), "learned": cur.get("learned", False)}
                if any(j["id"] == jid for j in store.get_jobs()):
                    store.update_job(jid, outcome=info["kind"])
        if info["kind"] == "declined":
            actions["learn"].append(jid)
        if info["kind"] in ("interview", "assessment", "offer"):
            actions["news"].append({"job": jid, "kind": info["kind"], "company": job.get("company"),
                                    "title": job.get("title"), "subject": m["subject"]})
    state["seen_ids"] = state.get("seen_ids", [])[-3000:]
    state["log"] = state.get("log", [])[-500:]
    state["last_check"] = datetime.now().isoformat(timespec="seconds")
    if actions["news"]:
        state.setdefault("news", []).extend(dict(n, at=datetime.now().isoformat(timespec="seconds"), seen=False)
                                            for n in actions["news"])
    store._write("inbox.json", state)
    store._write("outcomes.json", outcomes)
    return actions


# ── learn from a decline ─────────────────────────────────────

LEARN_SYSTEM = """A job application was declined. You get the job ad, the CV that was sent, the applicant's real
CV (the only source of truth), and the reason the employer gave, if any (usually none).
Most rejections give no reason, so treat everything you say as a likely explanation, not a fact.

Return:
- cv_lessons: 0-3 short, general instructions for writing future CVs for SIMILAR roles, about things the real CV
  genuinely shows that the sent CV under-sold or buried (e.g. "For QA roles, put the Playwright regression suite
  in the summary"). Compare the ad's requirements with the CV that was sent, line by line: which requirements the
  applicant meets but the sent CV showed weakly, late, or in different words than the ad used; whether the most
  relevant role or project was buried; whether the summary spoke to this kind of job. Each lesson must be
  something a writer can act on next time. Never suggest claiming anything the real CV doesn't show.
- skill_gaps: 0-3 requirements in the ad that the real CV doesn't show (e.g. "ISTQB certification",
  "performance testing with JMeter"). These are for the applicant to know about; they are never added to a CV.
- role_pattern: 2-5 words naming the kind of role (e.g. "graduate QA tester")."""

LEARN_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["cv_lessons", "skill_gaps", "role_pattern"],
                "properties": {"cv_lessons": {"type": "array", "items": {"type": "string"}},
                               "skill_gaps": {"type": "array", "items": {"type": "string"}},
                               "role_pattern": {"type": "string"}}}


def _merge(items, new, role):
    norm = lambda t: re.sub(r"[^a-z0-9 ]", "", t.lower()).strip()
    for t in new:
        t = t.strip()
        if not t:
            continue
        hit = next((x for x in items if norm(x["text"]) == norm(t)), None)
        if hit:
            hit["count"] = hit.get("count", 1) + 1
            hit["last"] = datetime.now().date().isoformat()
        else:
            items.append({"text": t, "count": 1, "role": role, "last": datetime.now().date().isoformat()})
    return items[-40:]


def learn_from_decline(job_id, log=print):
    """Work out what to do differently, from a declined application. Writes data/lessons.json."""
    from . import answerer, tailor
    outcomes = store._read("outcomes.json", {})
    o = outcomes.get(job_id) or {}
    if o.get("learned") or not answerer.available():
        return None
    folder = tailor.job_dir(job_id)
    ad = (folder / "description.txt").read_text(encoding="utf-8", errors="ignore") if (folder / "description.txt").exists() else ""
    if len(ad) < 200:
        log(f"Learner: no saved job ad for {o.get('title')} at {o.get('company')}, so nothing to learn from it.")
        o["learned"] = True
        outcomes[job_id] = o
        store._write("outcomes.json", outcomes)
        return None
    sent = tailor.load(job_id)
    profile = store.get_profile()
    try:
        import anthropic
        ask = (f"<job_ad>\n{o.get('title')} at {o.get('company')}\n\n{ad[:12000]}\n</job_ad>\n\n"
               + (f"<cv_that_was_sent>\n{json.dumps(sent.get('cv'), ensure_ascii=False)[:8000]}\n</cv_that_was_sent>\n\n"
                  + (f"<writer_requirement_map>\n{json.dumps(sent.get('requirements'), ensure_ascii=False)[:4000]}\n"
                     "</writer_requirement_map>\n\n" if sent.get("requirements") else "")
                  if sent else "<cv_that_was_sent>The applicant's standard CV (below) was sent.</cv_that_was_sent>\n\n")
               + f"<reason_employer_gave>{o.get('reason_given') or 'none given'}</reason_employer_gave>")
        msg = anthropic.Anthropic().messages.create(
            model=answerer.MODEL, max_tokens=2000, system=LEARN_SYSTEM,
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": LEARN_SCHEMA}},
            messages=[{"role": "user", "content": tailor._cv_source(profile) + [{"type": "text", "text": ask}]}])
        data = json.loads(next(b.text for b in msg.content if b.type == "text"))
    except Exception as e:
        log(f"Learner: couldn't learn from the decline ({e.__class__.__name__}) — will try again next check")
        return None
    lessons = store._read("lessons.json", {"cv_lessons": [], "skill_gaps": []})
    role = data.get("role_pattern", "")
    lessons["cv_lessons"] = _merge(lessons.get("cv_lessons", []), data.get("cv_lessons", []), role)
    lessons["skill_gaps"] = _merge(lessons.get("skill_gaps", []), data.get("skill_gaps", []), role)
    store._write("lessons.json", lessons)
    o["learned"] = True
    o["lessons"] = data
    outcomes[job_id] = o
    store._write("outcomes.json", outcomes)
    log(f"Learner: from the {o.get('title')} decline — " +
        "; ".join((data.get("cv_lessons") or [])[:2] + [f"gap: {g}" for g in (data.get("skill_gaps") or [])[:2]])[:300])
    return data

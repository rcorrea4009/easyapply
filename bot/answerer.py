"""Answers employer questions the built-in rules don't know, using Claude.

Claude sees your real CV, your "My details" and the job ad, and answers only from those facts.
When it can't tell (e.g. "Do you hold a security clearance?" and your CV doesn't say), it says so
and the question goes to you as a box on the Jobs tab, as before.
"""
import json
import os
import re

from . import tailor

MODEL = "claude-opus-5-5"

SYSTEM = """You fill in job application forms for one real person, using their CV, their details and the job ad.
For each question you get, give the answer they would give.

Rules:
- Use only facts from the CV and details. Never invent qualifications, licences, clearances, employers,
  dates or numbers. If the honest answer needs a fact you don't have, set known=false.
- Yes/no questions about skills or experience: answer from the CV. If the CV clearly shows it, "Yes".
  If it clearly doesn't, "No". If unclear, known=false.
- Personal identity questions (title / salutation such as Mr, Ms, Mrs, Miss or Mx, gender, pronouns, ethnicity, Aboriginal / Torres Strait Islander or Māori status,
  disability, sexuality, religion, age, date of birth, marital status): known=false unless the applicant's
  details state the answer outright. Never infer these from the CV or name.
- Consent / privacy / data retention / "I agree" questions: agree.
- Use the boxes filled just above a question to tell which section it belongs to. In a work-history or
  education entry, answer about THAT past job or course from the CV, never about the job being applied for.
  If the CV doesn't give that detail (e.g. the department of a past job), known=false.
- When options are listed, the answer must be exactly one of the options, copied character for character.
- Free-text questions ("why do you want this role", "describe your experience with X"): 2-5 plain sentences
  in first person, specific to this job and grounded in the CV. No stock phrases, no em dashes.
- Short fields (a number, a name, a date): just the value."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["known", "answer"],
          "properties": {"known": {"type": "boolean"}, "answer": {"type": "string"}}}

_job = None          # the job being applied for
_profile = None
_cache = {}          # question -> answer (or None) for this job
recent = []          # (question, answer) just filled on the form, so Claude knows which section a box is in
_disabled = False    # set after the key is rejected, so we stop trying


def available():
    return tailor.available() and not _disabled


def start(job, profile):
    """Call before applying to a job."""
    global _job, _profile
    _job, _profile = job, profile
    _cache.clear()
    recent.clear()


def _description():
    if not _job:
        return ""
    f = tailor.job_dir(_job["id"]) / "description.txt"
    return f.read_text(encoding="utf-8", errors="ignore")[:15000] if f.exists() else ""


STEP_SYSTEM = """You help a bot fill in a job application on a company website. The bot has filled in the fields
it could and can't tell which button moves the application forward. You get the page text and its buttons.

Pick the ONE button that moves this application to its next step or sends it. Examples: "Register",
"Create profile", "Apply with my details", "Save & Continue", "Review", "Next", "Apply manually",
"Submit application".
Never pick: sign in / register with Facebook, Google, LinkedIn or SEEK, Decline, Cancel, Back, Withdraw, Delete,
Print, Save draft / save for later, cookie buttons, job alerts, newsletters, share links, other jobs.
final=true when clicking it would send the finished application to the employer.
If nothing fits, or the page is an error, a captcha or a different job, choose -1 and say why in reason."""

STEP_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["choice", "final", "reason"],
               "properties": {"choice": {"type": "integer"}, "final": {"type": "boolean"}, "reason": {"type": "string"}}}


def next_step(page_text, buttons, log=print):
    """Ask Claude which of `buttons` (list of labels) moves the application on.
    Returns (index or None, final: bool, reason)."""
    global _disabled
    if not available() or not buttons:
        return None, False, ""
    try:
        import anthropic
        listing = "\n".join(f"{i}: {b}" for i, b in enumerate(buttons))
        ask = (f"Job: {(_job or {}).get('title')} at {(_job or {}).get('company')}\n\n"
               f"<page_text>\n{page_text[:6000]}\n</page_text>\n\nButtons:\n{listing}")
        msg = anthropic.Anthropic().messages.create(
            model=MODEL, max_tokens=4000, system=STEP_SYSTEM,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": STEP_SCHEMA}},
            messages=[{"role": "user", "content": ask}])
        data = json.loads(next(b.text for b in msg.content if b.type == "text"))
        i = data["choice"]
        if 0 <= i < len(buttons):
            log(f"  Claude: click “{buttons[i][:50]}” ({data['reason'][:100]})")
            return i, bool(data["final"]), data["reason"]
        log(f"  Claude: no button to press here — {data['reason'][:150]}")
        return None, False, data["reason"]
    except Exception as e:
        if "401" in str(e) or "authentication" in str(e).lower():
            _disabled = True
        log(f"  Claude couldn't help with this page ({e.__class__.__name__})")
        return None, False, ""


def answer(question, options=None, log=print, multi=False):
    """Return Claude's answer to a form question, or None when it can't answer it truthfully."""
    global _disabled
    if not available() or not _job or not question.strip():
        return None
    options = [o.strip() for o in (options or []) if o and o.strip()
               and not re.match(r"^(select|choose|please|no selection|none selected|not selected|-+)", o.strip(), re.I)]
    above = "\n".join(f"- {q}: {a}" for q, a in recent[-8:])
    # the same label ("Employer name") means different things in different sections, so cache per section
    key = question + "||" + "|".join(options) + "||" + "|".join(a for _, a in recent[-3:])
    if key in _cache:
        return _cache[key]
    try:
        import anthropic
        cv = tailor._cv_source(_profile)
        if cv:
            cv[-1] = dict(cv[-1], cache_control={"type": "ephemeral"})  # same CV for every question: cache it
        details = {k: v for k, v in _profile.items() if not k.startswith("_") and k not in
                   ("resume_path", "cover_letter_path", "master_cv_text") and v not in ("", None, [])}
        # never send anything password-like to Claude (e.g. a password typed into a question box)
        details["custom_answers"] = [c for c in details.get("custom_answers") or []
                                     if not re.search(r"pass ?word|passcode|\bpin\b|secret", c.get("match", ""), re.I)]
        if question and re.search(r"pass ?word|passcode|\bpin\b", question, re.I):
            return None
        ask = (f"<applicant_details>\n{json.dumps(details, indent=1, ensure_ascii=False)}\n</applicant_details>\n\n"
               f"<job_ad>\nTitle: {_job.get('title')}\nCompany: {_job.get('company')}\n\n{_description()}\n</job_ad>\n\n"
               + (f"Boxes just above this one on the form (they show which section it's in, e.g. one past job "
                  f"in your work history):\n{above}\n\n" if above else "")
               + f"Question on the application form: {question}\n"
               + ((("Tick-boxes — choose one or more that genuinely fit the CV, copied exactly and separated by ' | ':\n"
                    if multi else "Options (answer must be exactly one of these):\n")
                   + "\n".join(f"- {o}" for o in options))
                  if options else "This is a typing box."))
        msg = anthropic.Anthropic().messages.create(
            model=MODEL, max_tokens=4000, system=SYSTEM,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": cv + [{"type": "text", "text": ask}]}])
        text = next(b.text for b in msg.content if b.type == "text")
        data = json.loads(text)
        ans = data["answer"].strip() if data.get("known") and data.get("answer", "").strip() else None
        if ans and options:
            low = {o.lower(): o for o in options}
            parts = [low.get(p.strip().lower()) for p in (ans.split("|") if multi else [ans])]
            ans = " | ".join(p for p in parts if p) or None
        _cache[key] = ans
        if ans:
            log(f"  Claude answered: {question[:60]} -> {ans[:60]}{'…' if len(ans) > 60 else ''}")
        else:
            log(f"  Claude can't answer from your CV: {question[:80]} (leaving it for you)")
        return ans
    except Exception as e:
        if "401" in str(e) or "authentication" in str(e).lower():
            _disabled = True
            log("  ⚠ Claude rejected the ANTHROPIC_API_KEY in your .env — questions will be left for you.")
        else:
            log(f"  Claude couldn't answer '{question[:50]}' ({e.__class__.__name__}: {str(e)[:100]})")
        _cache[key] = None
        return None

"""Verifier: the last check before an application is sent.

It looks at the filled-in form as the site shows it (not at what the bot meant to type) and decides
"submit" or "hold". Code checks run first; Claude only gets a say at the end and can only make it hold.
If anything can't be checked, the answer is hold: the safe side.

Probation: a site the bot hasn't applied through yet must have its first 2 applications approved by you
(you press Submit on the review screen) before the bot sends there by itself.
"""
import json
import re

from . import store
from .common import _MARKETING, shows_job_title

PROBATION = 2   # applications you approve on a site before it may auto-submit there

_READ_JS = r"""() => {
  const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
                      return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const label = el => {
    let t = (el.labels && el.labels[0] && el.labels[0].innerText) || el.getAttribute('aria-label') || '';
    if (!t && el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) t = l.innerText; }
    if (!t) { const fs = el.closest('fieldset'); const lg = fs && fs.querySelector('legend'); if (lg) t = lg.innerText; }
    if (!t && el.parentElement) t = el.parentElement.innerText;
    return (t || el.name || '').replace(/\s+/g, ' ').trim().slice(0, 160);
  };
  const out = [];
  for (const el of document.querySelectorAll('input, select, textarea')) {
    const type = (el.type || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image', 'search', 'password'].includes(type)) continue;
    if (type !== 'file' && !vis(el)) continue;
    const required = el.required || el.getAttribute('aria-required') === 'true';
    let value = el.value || '', empty = !value.trim();
    if (type === 'checkbox' || type === 'radio') {
      if (type === 'radio') {
        const group = el.name ? document.querySelectorAll(`input[type=radio][name="${CSS.escape(el.name)}"]`) : [el];
        empty = ![...group].some(r => r.checked);
      } else empty = !el.checked;
      value = el.checked ? 'checked' : '';
    }
    if (type === 'file') { empty = !(el.files && el.files.length); value = empty ? '' : [...el.files].map(f => f.name).join(', '); }
    if (el.tagName === 'SELECT') { const o = el.selectedOptions[0]; value = o ? o.text : '';
      empty = !o || !el.value || /^(select|choose|please)/i.test(o.text.trim()); }
    out.push({type, label: label(el), value: value.slice(0, 200), empty, required, checked: !!el.checked});
  }
  // custom drop-downs (e.g. Workday) show their choice as button text
  for (const b of document.querySelectorAll('button[aria-haspopup=listbox]')) {
    if (!vis(b)) continue;
    const t = (b.innerText || '').trim();
    out.push({type: 'listbox', label: label(b), value: t, required: b.getAttribute('aria-required') === 'true'
              || /\*/.test(label(b)), empty: !t || /^(select one|select|choose)/i.test(t), checked: false});
  }
  return out;
}"""


def _norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^\w@.+ ]", " ", (s or "").lower())).strip()


def _digits(s):
    return re.sub(r"\D", "", s or "")


def _value_shown(value, text):
    """Is this answer visible in the page text? (lenient on punctuation, spaces and phone formats)"""
    v = _norm(value)
    if not v:
        return True
    if v in text:
        return True
    d = _digits(value)
    if len(d) >= 6 and (d in _digits(text) or d.lstrip("0") in _digits(text)):
        return True  # "0400 000 000" shown as "+61 400 000 000"
    words = [w for w in v.split() if len(w) > 2]
    return bool(words) and len(value) > 60 and sum(w in text for w in words) >= 0.8 * len(words)


# ── trust per site (probation) ───────────────────────────────

def trust(host):
    return int((store._read("trust.json", {}).get(host) or {}).get("approved", 0))


def trusted(host):
    return trust(host) >= PROBATION


def record_approval(host):
    """You pressed Submit on the review screen: one more approval for this site."""
    if not host:
        return
    with store._lock:
        data = store._read("trust.json", {})
        entry = data.setdefault(host, {"approved": 0})
        entry["approved"] = int(entry.get("approved", 0)) + 1
        store._write("trust.json", data)


def reset_trust(host, why=""):
    """You had to step in and change things on this site: back on probation."""
    if not host:
        return
    with store._lock:
        data = store._read("trust.json", {})
        data[host] = {"approved": 0, "reset_because": why[:200]}
        store._write("trust.json", data)


# ── the check ────────────────────────────────────────────────

def check(page, job, fill_log, use_claude=False, log=print):
    """Returns {"ok": bool, "reasons": [...], "passed": [...]}: ok=False means hold for you."""
    reasons, passed = [], []
    try:
        fields = page.evaluate(_READ_JS)
        body = page.locator("body").inner_text()[:40000]
    except Exception as e:
        return {"ok": False, "reasons": [f"Couldn't read the form to check it ({e.__class__.__name__})"], "passed": []}
    text = _norm(body + " " + " ".join(f["value"] for f in fields))

    # 1. right job
    company_ok = bool(job.get("company")) and _norm(job["company"]) in _norm(body + " " + page.url)
    if shows_job_title(page, job) or company_ok:
        passed.append("It's the right job")
    else:
        reasons.append(f"Couldn't see “{job.get('title')}” or {job.get('company') or 'the company'} on the form — "
                       "it might be a different job")

    # 2. required boxes filled
    empty = [f["label"] or f["type"] for f in fields if f["required"] and f["empty"] and f["type"] != "checkbox"]
    if empty:
        reasons.append("Required questions still empty: " + "; ".join(x[:60] for x in empty[:5]))
    else:
        passed.append("Every required question is filled")

    # 3. what the bot typed is what the site shows (catches drop-downs that picked something else)
    wrong = []
    for f in fill_log or []:
        if f.get("source") == "upload":
            continue
        lab = _norm(re.sub(r"\*", "", f.get("field", "")))
        shown_here = [x for x in fields if lab and _norm(x["label"]).startswith(lab[:40])]
        if shown_here:   # the box is on this page: compare with its current value
            cur = " ".join(x["value"] for x in shown_here)
            if f["value"] and not any(x["empty"] for x in shown_here if x["type"] not in ("radio", "checkbox")) \
                    and not _value_shown(f["value"], _norm(cur) + " " + text):
                wrong.append(f"{f['field'][:50]}: meant “{f['value'][:40]}”, form shows “{cur[:40]}”")
        elif lab and lab[:40] in text and not _value_shown(f["value"], text):
            wrong.append(f"{f['field'][:50]}: “{f['value'][:40]}” isn't shown on the review page")
    if wrong:
        reasons.append("Answers don't match what the form shows: " + "; ".join(wrong[:4]))
    elif fill_log:
        passed.append(f"All {len(fill_log)} answers read back correctly")

    # 4. files: a CV went up, and it's this job's (or your standard one)
    files = [f for f in fill_log or [] if f.get("source") == "upload"]
    need_file = any(f["type"] == "file" and f["required"] and f["empty"] for f in fields)
    if need_file:
        reasons.append("A required file (CV / letter) isn't attached")
    elif files:
        passed.append("CV attached: " + ", ".join(f["value"] for f in files)[:80])

    # 5. consent boxes: no marketing ones ticked
    mk = [f["label"] for f in fields if f["type"] == "checkbox" and f["checked"] and _MARKETING.search(f["label"])]
    if mk:
        reasons.append("A marketing / job-alert box is ticked: " + mk[0][:80])
    else:
        passed.append("No marketing boxes ticked")

    # 6. Claude reads the whole page for anything odd; it can only hold, never overrule a failed check
    if use_claude and not reasons:
        problems = _claude_review(job, body, fill_log, log)
        if problems is None:
            reasons.append("Claude couldn't review the page, so it's held to be safe")
        elif problems:
            reasons.append("Claude flagged: " + "; ".join(problems[:4]))
        else:
            passed.append("Claude found nothing odd")
    return {"ok": not reasons, "reasons": reasons, "passed": passed}


_REVIEW_SYSTEM = """You are the final checker of a job application before it is sent for a real person.
You see the page text of the filled-in form (or its review page) and the answers the bot gave.
Report only concrete problems that would embarrass the applicant or be untrue:
- an answer about a different company or role than the job applied for
- two answers that contradict each other
- placeholder or template text left in ({company}, [Name], lorem ipsum, "...")
- a value in the wrong kind of box (a phone number as a name, a URL as a salary)
- a free-text answer that is cut off, garbled or in the wrong language
Do not flag style, missing optional questions, or things you simply can't verify. If nothing is wrong,
return an empty list."""

_REVIEW_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["problems"],
                  "properties": {"problems": {"type": "array", "items": {"type": "string"}}}}


def _claude_review(job, body, fill_log, log):
    from . import answerer
    if not answerer.available():
        return None
    try:
        import anthropic
        ask = (f"<job>{job.get('title')} at {job.get('company')}</job>\n"
               f"<answers_the_bot_gave>\n{json.dumps(fill_log or [], ensure_ascii=False)[:6000]}\n</answers_the_bot_gave>\n"
               f"<page_text>\n{body[:12000]}\n</page_text>")
        msg = anthropic.Anthropic().messages.create(
            model=answerer.MODEL, max_tokens=2000, system=_REVIEW_SYSTEM,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": _REVIEW_SCHEMA}},
            messages=[{"role": "user", "content": ask}])
        data = json.loads(next(b.text for b in msg.content if b.type == "text"))
        return [p for p in data.get("problems", []) if p.strip()]
    except Exception as e:
        log(f"  Verifier: Claude review failed ({e.__class__.__name__})")
        return None

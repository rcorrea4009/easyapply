"""Writes a tailored CV and cover letter for one job, using Claude.

Your real CV (the resume file in "My details", or the CV text you paste there) is the only
source of facts: Claude re-orders, re-words and emphasises, but must not invent anything.
After writing, a "humaniser" check looks for stock AI phrases and asks for a rewrite if any slipped in.
"""
import base64
import html
import json
import os
import re
from pathlib import Path

DOCS = Path(__file__).resolve().parent.parent / "data" / "applications"
MODEL = "claude-opus-5-5"

# Phrases that make writing sound machine-made or like a template.
CLICHES = [
    r"\bi am (thrilled|excited|delighted|eager) to\b", r"\bpassionate\b", r"\bleverag", r"\bsynerg",
    r"\bdynamic\b", r"\bfast-paced\b", r"\bdelve", r"\btapestry\b", r"\bspearhead", r"\bresults-driven\b",
    r"\bdetail-oriented\b", r"\bteam player\b", r"\bgo-getter\b", r"\bthink outside the box\b",
    r"\bproven track record\b", r"\bin today'?s\b", r"\bunwavering\b", r"\bseamless", r"\brobust\b",
    r"\bnavigat(e|ing) the\b", r"\bcutting-edge\b", r"\bvibrant\b", r"\bmeticulous", r"\bshowcas",
    r"\btestament to\b", r"\bharness", r"\bempower", r"\belevate\b", r"\bresonat", r"\bboast",
    r"\bi am confident that\b", r"\bperfect fit\b", r"\bideal candidate\b", r"\bwhole-heartedly\b",
    r"\bto whom it may concern\b", r"\bthank you for considering\b", r"\bplease find attached\b",
    r"—",  # em dash is a strong AI tell
]

SYSTEM = """You write job applications for one real person. You get their real CV and one job ad.
You produce a CV tailored to that ad and a cover letter, as JSON.

Facts:
- Use only facts that are in the CV or the applicant's details. Never invent employers, job titles,
  dates, degrees, certifications, tools, numbers or achievements. If the ad asks for something the
  CV doesn't show, leave it out of the CV and don't claim it in the letter; mention it in match_notes.
- You may reword, reorder, merge and trim bullet points, and choose which skills and roles to put first,
  so the parts that match the ad are easy to find. Keep the dates and titles exactly as given.
- Use the ad's own words for skills where the CV genuinely shows that skill (it helps with
  applicant-tracking systems), but don't keyword-stuff.

CV:
- One to two pages. A 2-3 sentence summary written for this role, in first person without "I"
  (e.g. "Data analyst with four years in retail reporting...").
- Bullets start with a plain past-tense verb and say what was done and, when the CV gives one, the result.
  Most recent role first; older or irrelevant roles get fewer bullets.

Cover letter:
- 220-320 words, 3-4 short paragraphs, plus "Dear Hiring Manager," (or the contact's name if the ad gives one)
  and a sign-off with the applicant's name.
- Sound like a capable person writing a careful email, not a template. Open with something specific to
  this employer or role, not "I am writing to apply". Pick the two or three strongest matches between the
  CV and the ad and give a concrete example for each. End with a simple, confident line about talking further.
- Plain words, varied sentence length, contractions are fine. Australian/British spelling unless the ad
  uses American spelling.
- Do not use: em dashes, "passionate", "thrilled", "excited to", "leverage", "dynamic", "fast-paced",
  "proven track record", "results-driven", "detail-oriented", "team player", "delve", "spearhead",
  "seamless", "robust", "cutting-edge", "testament", "ideal candidate", "perfect fit", "I am confident that",
  "Thank you for considering my application", or similar stock phrases.

match_notes: 2-4 short lines for the applicant only: what in their CV matches the ad best, and any
requirement they don't seem to meet."""

_STR = {"type": "string"}
_STRS = {"type": "array", "items": _STR}


def _obj(props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


SCHEMA = _obj({
    "cv": _obj({
        "headline": _STR,
        "summary": _STR,
        "skills": _STRS,
        "experience": {"type": "array", "items": _obj({
            "title": _STR, "company": _STR, "location": _STR, "dates": _STR, "bullets": _STRS})},
        "education": {"type": "array", "items": _obj({
            "qualification": _STR, "institution": _STR, "dates": _STR, "details": _STR})},
        "extra_sections": {"type": "array", "items": _obj({"heading": _STR, "items": _STRS})},
    }),
    "cover_letter": _STR,
    "match_notes": _STR,
})


def available():
    return bool(os.getenv("ANTHROPIC_API_KEY", "").strip())


def _cv_source(profile):
    """Return content blocks holding the applicant's real CV."""
    blocks = []
    rp = (profile.get("resume_path") or "").strip().strip('"')
    p = Path(rp) if rp else None
    if p and p.exists():
        if p.suffix.lower() == ".pdf":
            blocks.append({"type": "document", "title": "Applicant's current CV",
                           "source": {"type": "base64", "media_type": "application/pdf",
                                      "data": base64.standard_b64encode(p.read_bytes()).decode()}})
        elif p.suffix.lower() == ".docx":
            import docx
            text = "\n".join(par.text for par in docx.Document(str(p)).paragraphs)
            blocks.append({"type": "text", "text": f"<current_cv>\n{text}\n</current_cv>"})
        elif p.suffix.lower() in (".txt", ".md"):
            blocks.append({"type": "text", "text": f"<current_cv>\n{p.read_text(errors='ignore')}\n</current_cv>"})
    extra = (profile.get("master_cv_text") or "").strip()
    if extra:
        blocks.append({"type": "text", "text": f"<cv_text_from_applicant>\n{extra}\n</cv_text_from_applicant>"})
    return blocks


def cliche_hits(text):
    low = text.lower()
    return sorted({re.search(pat, low).group(0) for pat in CLICHES if re.search(pat, low)})


def _call(client, content):
    with client.beta.messages.stream(
        model=MODEL,
        max_tokens=32000,
        system=SYSTEM,
        thinking={"type": "adaptive"},
        output_config={"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA}},
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{"role": "user", "content": content}],
    ) as stream:
        msg = stream.get_final_message()
    if msg.stop_reason == "refusal":
        raise RuntimeError("Claude declined to write this application.")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("Claude's answer was cut off; try again.")
    text = next(b.text for b in msg.content if b.type == "text")
    return json.loads(text)


def _learned():
    """Writing rules you approved, and lessons from declined applications."""
    from . import learner, store
    rules = learner.style_rules()
    lessons = store._read("lessons.json", {}).get("cv_lessons") or []
    out = ""
    if rules:
        out += "<applicant_style_rules>\n" + "\n".join(f"- {r}" for r in rules) + "\n</applicant_style_rules>\n\n"
    if lessons:
        out += ("<lessons_from_declined_applications>\nEmphasis that would have helped in similar roles. Apply only "
                "where the CV genuinely supports it; never add anything the CV doesn't show:\n"
                + "\n".join(f"- {x.get('text')}" for x in lessons[-10:]) + "\n</lessons_from_declined_applications>\n\n")
    return out


def write_documents(job, description, profile, log=print):
    """Returns dict with cv, cover_letter, match_notes. Raises on failure."""
    import anthropic
    if not available():
        raise RuntimeError("Add ANTHROPIC_API_KEY to your .env file to write tailored CVs.")
    cv_blocks = _cv_source(profile)
    if not cv_blocks:
        raise RuntimeError("Add your resume file (PDF/DOCX) or paste your CV text in 'My details' first.")

    applicant = {k: profile.get(k, "") for k in (
        "first_name", "last_name", "email", "phone", "city", "country", "linkedin_url", "website",
        "headline", "summary", "years_experience", "work_rights", "notice_period")}
    ask = (f"<applicant_details>\n{json.dumps(applicant, indent=1)}\n</applicant_details>\n\n"
           f"<job_ad>\nTitle: {job.get('title')}\nCompany: {job.get('company')}\n"
           f"Location: {job.get('location')}\n\n{description[:20000]}\n</job_ad>\n\n"
           + _learned()
           + "Write the tailored CV and cover letter for this job.")
    client = anthropic.Anthropic()
    log(f"  writing tailored CV + cover letter with Claude…")
    data = _call(client, cv_blocks + [{"type": "text", "text": ask}])

    # Humaniser pass: one rewrite if stock phrases slipped in.
    hits = cliche_hits(data["cover_letter"] + " " + data["cv"]["summary"] + " "
                       + " ".join(b for e in data["cv"]["experience"] for b in e["bullets"]))
    if hits:
        log(f"  rewording to sound more natural (removing: {', '.join(hits)})")
        fix = (ask + "\n\nHere is your previous draft:\n" + json.dumps(data)
               + "\n\nIt uses these stock phrases or characters: " + ", ".join(repr(h) for h in hits)
               + ". Rewrite it so none of them appear, keeping every fact the same. "
                 "Read the cover letter aloud in your head: it should sound like a real person.")
        data = _call(client, cv_blocks + [{"type": "text", "text": fix}])

    # Writing Critic: every claim must come from your real CV. Up to 2 rewrites, else don't use it.
    from . import critic
    for attempt in range(3):
        problems = critic.code_check(data, profile, description)
        err = None
        for _ in range(2):
            try:
                problems += critic.claude_check(client, cv_blocks, data, profile, MODEL)
                err = None
                break
            except Exception as e:   # e.g. overloaded: try once more
                err = e
        if err is not None:
            raise RuntimeError(f"the truth check couldn't run ({err.__class__.__name__}), so the tailored "
                               "documents weren't used")
        if not problems:
            log("  ✓ truth check passed: everything in the new CV and letter is in your real CV")
            data["critic"] = {"result": "pass", "rewrites": attempt}
            return data
        if attempt == 2:
            raise RuntimeError("the tailored CV still claimed things your CV doesn't show ("
                               + "; ".join(problems[:3])[:300] + "), so it wasn't used")
        log("  fixing claims your CV doesn't support: " + "; ".join(problems[:4])[:300])
        fix = (ask + "\n\nHere is your previous draft:\n" + json.dumps(data)
               + "\n\nA fact-checker compared it with the real CV and found these problems:\n"
               + "\n".join(f"- {p}" for p in problems)
               + "\n\nRewrite it so every claim is supported by the CV: remove or correct each problem. "
                 "Keep everything else, and keep it sounding natural with none of the banned phrases.")
        data = _call(client, cv_blocks + [{"type": "text", "text": fix}])
    return data


# ── rendering ─────────────────────────────────────────────────────────
_CSS = """
@page { size: A4; margin: 16mm 17mm; }
body { font: 10.5pt/1.42 "Segoe UI", Calibri, Arial, sans-serif; color: #1d1d1f; }
h1 { font-size: 21pt; margin: 0; letter-spacing: .2px; }
.head { color: #444; margin: 2px 0 10px; }
.contact { font-size: 9.5pt; color: #555; margin-bottom: 12px; }
h2 { font-size: 10.5pt; text-transform: uppercase; letter-spacing: 1.2px; color: #2b4a8a;
     border-bottom: 1px solid #c9d3e6; padding-bottom: 2px; margin: 14px 0 6px; }
.role { margin-bottom: 8px; page-break-inside: avoid; }
.row { display: flex; justify-content: space-between; gap: 12px; }
.row b { font-weight: 650; } .muted { color: #666; font-size: 9.5pt; white-space: nowrap; }
ul { margin: 3px 0 0 16px; padding: 0; } li { margin: 1px 0; }
.skills { line-height: 1.6; }
.letter p { margin: 0 0 11px; } .letter { font-size: 11pt; line-height: 1.55; }
"""


def _e(s):
    return html.escape(str(s or ""))


def cv_html(cv, profile):
    name = f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip()
    contact = " · ".join(x for x in (profile.get("phone"), profile.get("email"), profile.get("city"),
                                     profile.get("linkedin_url"), profile.get("website")) if x)
    parts = [f"<h1>{_e(name)}</h1><div class=head>{_e(cv.get('headline'))}</div><div class=contact>{_e(contact)}</div>",
             f"<h2>Profile</h2><p>{_e(cv.get('summary'))}</p>"]
    if cv.get("skills"):
        parts.append("<h2>Key skills</h2><div class=skills>" + " · ".join(_e(s) for s in cv["skills"]) + "</div>")
    if cv.get("experience"):
        parts.append("<h2>Experience</h2>")
        for r in cv["experience"]:
            where = ", ".join(x for x in (r.get("company"), r.get("location")) if x)
            parts.append(f"<div class=role><div class=row><span><b>{_e(r.get('title'))}</b> · {_e(where)}</span>"
                         f"<span class=muted>{_e(r.get('dates'))}</span></div><ul>"
                         + "".join(f"<li>{_e(b)}</li>" for b in r.get("bullets", [])) + "</ul></div>")
    if cv.get("education"):
        parts.append("<h2>Education</h2>")
        for ed in cv["education"]:
            det = f"<div>{_e(ed.get('details'))}</div>" if ed.get("details") else ""
            parts.append(f"<div class=role><div class=row><span><b>{_e(ed.get('qualification'))}</b> · "
                         f"{_e(ed.get('institution'))}</span><span class=muted>{_e(ed.get('dates'))}</span></div>{det}</div>")
    for sec in cv.get("extra_sections", []):
        parts.append(f"<h2>{_e(sec.get('heading'))}</h2><ul>" + "".join(f"<li>{_e(i)}</li>" for i in sec.get("items", [])) + "</ul>")
    return f"<html><head><meta charset=utf-8><style>{_CSS}</style></head><body>{''.join(parts)}</body></html>"


def letter_html(text, profile):
    name = f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip()
    contact = " · ".join(x for x in (profile.get("phone"), profile.get("email"), profile.get("city")) if x)
    paras = "".join(f"<p>{_e(p).replace(chr(10), '<br>')}</p>" for p in re.split(r"\n\s*\n", text.strip()))
    return (f"<html><head><meta charset=utf-8><style>{_CSS}</style></head><body>"
            f"<h1>{_e(name)}</h1><div class=contact>{_e(contact)}</div><div class=letter>{paras}</div></body></html>")


def _safe(s):
    return re.sub(r"[^A-Za-z0-9]+", "_", s or "").strip("_")[:40]


def job_dir(job_id):
    d = DOCS / _safe(job_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def render(pw_browser, job, data, profile):
    """Save PDFs + editable text. Returns (cv_path, letter_path)."""
    d = job_dir(job["id"])
    who = _safe(f"{profile.get('first_name', '')}_{profile.get('last_name', '')}") or "CV"
    cv_path = d / f"{who}_CV.pdf"
    cl_path = d / f"{who}_Cover_Letter.pdf"
    (d / "documents.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    page = pw_browser.new_page()
    try:
        page.set_content(cv_html(data["cv"], profile))
        page.pdf(path=str(cv_path), format="A4", print_background=True)
        page.set_content(letter_html(data["cover_letter"], profile))
        page.pdf(path=str(cl_path), format="A4", print_background=True)
    finally:
        page.close()
    return cv_path, cl_path


def load(job_id):
    f = job_dir(job_id) / "documents.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None

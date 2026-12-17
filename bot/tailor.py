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
    r"\butili[sz]", r"\bstreamlin", r"\bfoster", r"\borchestrat", r"\bchampion", r"\bpivotal\b", r"\binstrumental\b",
    r"\bhoned\b", r"\bmultifaceted\b", r"\bkeen eye\b", r"\bself-starter\b", r"\bhighly motivated\b",
    r"\bhard-?working\b", r"\bhit the ground running\b", r"\bvaluable asset\b", r"\bmake a (meaningful|real) (impact|difference)\b",
    r"\balign(s|ed)? (perfectly |closely )?with my\b", r"\bi came across\b", r"\bcaught my (eye|attention)\b",
    r"\bi am writing to\b", r"\bi would welcome the opportunity\b", r"\bcontribute to your (team|organi[sz]ation)\b",
    r"\bjourney\b", r"\bin conclusion\b", r"\bexcellent communication skills\b", r"\bstrong foundation\b",
    r"\bwide range of\b", r"\beager to\b", r"\bpioneer", r"\bbolster", r"\brevolutioni[sz]", r"\bcultivat",
]

# Bullet openers that real people rarely use but generated CVs use constantly.
ROBOT_OPENERS = {"spearheaded", "orchestrated", "championed", "pioneered", "fostered", "cultivated", "bolstered",
                 "leveraged", "utilised", "utilized", "streamlined", "honed", "navigated", "revolutionised",
                 "revolutionized", "elevated", "empowered", "harnessed", "showcased", "ensured"}
SOFT_SKILLS = {"communication", "teamwork", "team work", "problem solving", "problem-solving", "time management",
               "attention to detail", "work ethic", "adaptability", "interpersonal skills", "critical thinking",
               "collaboration", "self-motivated", "multitasking", "organisational skills", "organizational skills"}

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

Matching the ad (do this first, in "requirements"):
- List what the ad asks for: every must-have and the main nice-to-haves (6-14 items).
- For each: ad_words = the exact words/phrases the ad uses for it (what a recruiter or an applicant-tracking
  system will look for); evidence = where the real CV shows it (short quote or paraphrase), or "" if it doesn't.
- Then write the CV so every requirement that HAS evidence is easy to see: in the summary, the skills line or a
  bullet, using the ad's words for it. Put the strongest matches first. Requirements without evidence stay out.

Write it the way the applicant would (it must not read as generated):
- Their real CV is your style guide: keep their way of describing their work, their level of formality and
  their own phrases wherever they still fit. Change what's needed for this job, not everything.
- Vary the bullets the way people really write: different lengths, different verbs, not every bullet ending in a
  result. No repeating patterns like "..., resulting in ..." or "..., ensuring ...". Plain verbs (built, ran,
  fixed, wrote, tested, set up, looked after, trained) over grand ones (spearheaded, orchestrated, leveraged).
- Skills: up to 12, concrete (tools, methods, domains), in the ad's wording where true. No soft-skill lists
  ("communication", "teamwork", "attention to detail"): show those through bullets instead.
- The summary starts with what they are/do (e.g. "Junior tester with..."), not with adjectives about themselves.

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
    "requirements": {"type": "array", "items": _obj({
        "requirement": _STR, "must_have": {"type": "boolean"}, "ad_words": _STRS, "evidence": _STR})},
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


WRITER_VERSION = 2   # bump when the writing rules change, so unsent documents are rewritten


def _lessons():
    from . import learner, store
    rules = learner.style_rules()
    lessons = sorted(store._read("lessons.json", {}).get("cv_lessons") or [],
                     key=lambda x: (x.get("count", 1), x.get("last", "")), reverse=True)[:12]
    return rules, lessons


def stamp():
    """Changes whenever you approve a writing rule or a rejection teaches a new lesson."""
    import hashlib
    rules, lessons = _lessons()
    return hashlib.sha1(json.dumps([WRITER_VERSION, rules, [x.get("text") for x in lessons]]).encode()).hexdigest()[:12]


def _learned():
    """Writing rules you approved, and lessons from declined applications."""
    rules, lessons = _lessons()
    out = ""
    if rules:
        out += "<applicant_style_rules>\n" + "\n".join(f"- {r}" for r in rules) + "\n</applicant_style_rules>\n\n"
    if lessons:
        def line(x):
            seen = f", seen {x['count']}x" if x.get("count", 1) > 1 else ""
            return f"- {x.get('text')} (from rejections for {x.get('role') or 'similar'} roles{seen})"
        out += ("<lessons_from_rejections>\nWhat earlier CVs under-sold, worked out from rejection emails. Apply the "
                "ones for roles like this job (most repeated first). They change emphasis and wording only: never "
                "add anything the CV doesn't show.\n" + "\n".join(line(x) for x in lessons)
                + "\n</lessons_from_rejections>\n\n")
    return out


# ── quality checks: does it match the ad, and does it read like a person wrote it ──
def _n(t):
    return " " + re.sub(r"[^a-z0-9+#]+", " ", str(t).lower()).strip() + " "


def _cv_text(data):
    cv = data.get("cv") or {}
    return " ".join([cv.get("headline", ""), cv.get("summary", ""), " ".join(cv.get("skills") or [])]
                    + [b for e in cv.get("experience") or [] for b in e.get("bullets") or []]
                    + [i for x in cv.get("extra_sections") or [] for i in x.get("items") or []])


def coverage(data):
    """Requirements the applicant HAS (per their real CV) but the tailored CV doesn't make visible,
    and ad words repeated so often it looks stuffed. Also the match score shown to you."""
    text = _n(_cv_text(data))
    reqs = data.get("requirements") or []
    have = [r for r in reqs if (r.get("evidence") or "").strip()]
    gaps, shown = [], 0
    for r in have:
        words = [w for w in r.get("ad_words") or [] if w.strip()] or [r.get("requirement", "")]
        if any(_n(w).strip() and _n(w) in text for w in words):
            shown += 1
        else:
            gaps.append(f"“{r.get('requirement')}” (your CV shows it: {r.get('evidence')[:90]}) isn't visible; "
                        f"the ad calls it: {', '.join(words[:3])}")
    stuffed = sorted({w for r in reqs for w in r.get("ad_words") or []
                      if len(w) > 2 and text.count(_n(w)) >= 5})
    missing = [r.get("requirement") for r in reqs if r.get("must_have") and not (r.get("evidence") or "").strip()]
    return {"shown": shown, "have": len(have), "total": len(reqs), "gaps": gaps,
            "stuffed": [f"“{w}” appears 5+ times, which looks keyword-stuffed" for w in stuffed],
            "missing_must_haves": missing}


_RESULT_TAIL = re.compile(r",\s*(resulting in|ensuring|leading to|which (led|resulted)|thereby|contributing to)\b", re.I)
_US_IZE = re.compile(r"\b(?!(?:size|prize|seize|citizen))\w{3,}iz(e|ed|es|ing|ation)\b", re.I)


def robot_signs(data, description=""):
    """Patterns that make a CV or letter look machine-made, beyond single stock phrases."""
    cv = data.get("cv") or {}
    bullets = [b.strip() for e in cv.get("experience") or [] for b in e.get("bullets") or [] if b.strip()]
    out = []
    if bullets:
        firsts = [re.sub(r"[^a-z]", "", b.split()[0].lower()) for b in bullets]
        for w in sorted(set(firsts)):
            if firsts.count(w) >= max(3, len(bullets) // 4 + 1):
                out.append(f"{firsts.count(w)} bullets start with “{w}”: vary the verbs")
        grand = sorted({w for w in firsts if w in ROBOT_OPENERS})
        if grand:
            out.append("bullets open with words people rarely use about themselves: " + ", ".join(grand))
        tails = sum(bool(_RESULT_TAIL.search(b)) for b in bullets)
        if tails >= 3:
            out.append(f"{tails} bullets use the same “..., resulting in / ensuring ...” shape")
        if len(bullets) >= 8:
            lens = [len(b.split()) for b in bullets]
            mean = sum(lens) / len(lens)
            sd = (sum((x - mean) ** 2 for x in lens) / len(lens)) ** .5
            if mean and sd / mean < 0.18:
                out.append("every bullet is about the same length: real CVs mix short and longer ones")
    for e in cv.get("experience") or []:
        if len(e.get("bullets") or []) > 7:
            out.append(f"{len(e['bullets'])} bullets for {e.get('title')}: keep it to the ones that matter for this job")
    soft = [x for x in cv.get("skills") or [] if x.strip().lower() in SOFT_SKILLS]
    if len(soft) >= 2:
        out.append("skills list has soft skills (" + ", ".join(soft) + "): show them in bullets instead")
    if len(cv.get("skills") or []) > 14:
        out.append(f"{len(cv['skills'])} skills listed: keep the 12 most relevant")
    if re.match(r"\s*(highly|results|motivated|dedicated|passionate|enthusiastic|dynamic|driven|hard-?working|"
                r"detail|ambitious|innovative)", cv.get("summary", ""), re.I):
        out.append("the summary opens with adjectives about yourself: start with what you do")
    letter = data.get("cover_letter", "")
    joiners = len(re.findall(r"(^|[.!?]\s+)(furthermore|moreover|additionally|in addition)\b", letter, re.I | re.M))
    if joiners >= 2:
        out.append("the letter links sentences with “Furthermore/Moreover/Additionally”: write it the way you'd talk")
    if not _US_IZE.search(description or ""):
        us = sorted({m.group(0).lower() for m in _US_IZE.finditer(_cv_text(data) + " " + letter)})
        if us:
            out.append("American spelling (" + ", ".join(us[:5]) + "): use Australian/NZ spelling (-ise)")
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
    log("  writing tailored CV + cover letter with Claude…")
    data = _call(client, cv_blocks + [{"type": "text", "text": ask}])

    # Up to 3 drafts. Each draft is checked for: facts not in your real CV (must be fixed, or the standard
    # documents are used), requirements you have that the CV doesn't show, and signs it was machine-written.
    from . import critic
    for attempt in range(3):
        truth = critic.code_check(data, profile, description)
        err = None
        for _ in range(2):
            try:
                truth += critic.claude_check(client, cv_blocks, data, profile, MODEL)
                err = None
                break
            except Exception as e:   # e.g. overloaded: try once more
                err = e
        if err is not None:
            raise RuntimeError(f"the truth check couldn't run ({err.__class__.__name__}), so the tailored "
                               "documents weren't used")
        cov = coverage(data)
        human = [f"stock phrase “{h}”" for h in cliche_hits(data["cover_letter"] + " " + _cv_text(data))] \
            + robot_signs(data, description)
        style = cov["gaps"] + cov["stuffed"] + human
        if not truth and not style:
            log(f"  ✓ checks passed: facts all from your CV · shows {cov['shown']}/{cov['have']} of the ad's "
                "requirements you have · reads like you wrote it")
            break
        if attempt == 2:
            break
        if truth:
            log("  fixing claims your CV doesn't support: " + "; ".join(truth[:3])[:250])
        if cov["gaps"] or cov["stuffed"]:
            log(f"  making more of your matching experience visible ({len(cov['gaps'])} requirement(s))")
        if human:
            log("  making it sound more like you: " + "; ".join(human[:3])[:250])
        fix = (ask + "\n\nHere is your previous draft:\n" + json.dumps(data, ensure_ascii=False)
               + "\n\nFix these, then return the whole thing again:\n"
               + ("\nFACTS the real CV doesn't support (remove or correct; this matters most):\n"
                  + "\n".join(f"- {p}" for p in truth) if truth else "")
               + ("\nREQUIREMENTS the applicant meets that the CV doesn't make visible (work each in, with the "
                  "ad's wording, only as far as the real CV supports):\n" + "\n".join(f"- {p}" for p in cov["gaps"] + cov["stuffed"])
                  if cov["gaps"] or cov["stuffed"] else "")
               + ("\nREADS AS MACHINE-WRITTEN (rewrite those parts the way the applicant writes in their real CV):\n"
                  + "\n".join(f"- {p}" for p in human) if human else "")
               + "\n\nKeep every fact true to the real CV and keep everything that was already good.")
        data = _call(client, cv_blocks + [{"type": "text", "text": fix}])

    if truth:
        raise RuntimeError("the tailored CV still claimed things your CV doesn't show ("
                           + "; ".join(truth[:3])[:300] + "), so it wasn't used")
    if style:
        log("  (left as is after 3 drafts: " + "; ".join(style[:3])[:250] + ")")
    data["critic"] = {"result": "pass", "rewrites": attempt}
    data["match"] = {k: cov[k] for k in ("shown", "have", "total", "missing_must_haves")}
    data["quality_notes"] = style
    data["stamp"] = stamp()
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

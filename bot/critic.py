"""Writing Critic: checks a tailored CV and cover letter against your real CV before they're used.

Truth comes first. Two checks, deliberately different from the writer:
1. Plain code: every employer, job title, date, qualification and number in the new documents must appear in
   your real CV text (or your details). Nothing an AI could talk its way past.
2. Claude, with a checker's prompt (not the writer's), lists any claim the CV doesn't support:
   a skill, tool, responsibility or achievement that isn't there.
If either finds something, the writer gets one or two rewrites with the exact problems; if it still fails,
your standard CV and letter are used instead and the job says why.
"""
import json
import re
from pathlib import Path


def source_text(profile):
    """Your real CV as plain text (PDF / Word / text file, plus the CV text you pasted)."""
    parts = []
    rp = (profile.get("resume_path") or "").strip().strip('"')
    p = Path(rp) if rp else None
    try:
        if p and p.exists():
            if p.suffix.lower() == ".pdf":
                from pypdf import PdfReader
                parts.append("\n".join((pg.extract_text() or "") for pg in PdfReader(str(p)).pages))
            elif p.suffix.lower() == ".docx":
                import docx
                d = docx.Document(str(p))
                parts.append("\n".join(par.text for par in d.paragraphs))
                for t in d.tables:
                    parts.extend(c.text for row in t.rows for c in row.cells)
            elif p.suffix.lower() in (".txt", ".md"):
                parts.append(p.read_text(errors="ignore"))
    except Exception:
        pass
    parts.append(profile.get("master_cv_text") or "")
    return "\n".join(x for x in parts if x.strip())


def _norm(s):
    s = (s or "").lower().replace("&", " and ").replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", re.sub(r"[^\w%$.+#/-]", " ", s)).strip()


_STOP = {"the", "and", "of", "in", "at", "for", "a", "an", "to", "with", "on", "pty", "ltd", "limited", "inc",
         "australia", "group", "bachelor", "master", "diploma", "certificate", "degree", "university"}


def _mostly_in(phrase, src, share=0.7):
    words = [w for w in _norm(phrase).split() if len(w) > 1 and w not in _STOP]
    if not words:
        return True
    return sum(1 for w in words if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", src)) >= share * len(words)


_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def _years(s):
    return set(re.findall(r"\b(19[5-9]\d|20[0-4]\d)\b", s or ""))


def _numbers(s):
    """Numbers that make a claim: 40%, $2m, 15 people, 3 years. (Not years, which are checked with dates.)"""
    out = set()
    for m in re.finditer(r"\$?\d[\d,]*(\.\d+)?\s*(%|k\b|m\b|million|billion)?", s or ""):
        raw = m.group(0).strip()
        digits = re.sub(r"[^\d.]", "", raw)
        if not digits or re.fullmatch(r"(19[5-9]\d|20[0-4]\d)", digits):
            continue
        if len(digits.replace(".", "")) == 1 and not m.group(2) and "$" not in raw:
            continue   # "1 of 2", "3 projects": single digits are too common to judge on their own
        out.add(digits.rstrip("."))
    return out


def code_check(data, profile, description=""):
    """Problems a plain text comparison can prove. Returns a list of strings (empty = passed)."""
    src_raw = source_text(profile)
    if len(src_raw.strip()) < 200:
        return []   # no readable CV text to compare against (e.g. a scanned PDF): Claude's check still runs
    details = " ".join(str(v) for k, v in profile.items() if isinstance(v, str) and not k.startswith("_")
                       and k not in ("cover_letter", "resume_path"))
    src = _norm(src_raw + " " + details)
    src_nums = _numbers(src_raw + " " + details + " " + (description or ""))   # the ad's own numbers are fine
    src_years = _years(src_raw)
    problems = []
    cv = data.get("cv") or {}
    for e in cv.get("experience") or []:
        if e.get("company") and not _mostly_in(e["company"], src):
            problems.append(f"Employer “{e['company']}” isn't in your CV")
        if e.get("title") and not _mostly_in(e["title"], src, 0.6):
            problems.append(f"Job title “{e['title']}” isn't in your CV")
        bad_years = _years(e.get("dates")) - src_years
        if bad_years:
            problems.append(f"Dates for {e.get('title') or e.get('company')}: {', '.join(sorted(bad_years))} isn't in your CV")
    for ed in cv.get("education") or []:
        for k in ("qualification", "institution"):
            if ed.get(k) and not _mostly_in(ed[k], src, 0.6):
                problems.append(f"{k.title()} “{ed[k]}” isn't in your CV")
        bad_years = _years(ed.get("dates")) - src_years
        if bad_years:
            problems.append(f"Education dates {', '.join(sorted(bad_years))} aren't in your CV")
    written = " ".join([cv.get("summary", ""), data.get("cover_letter", "")]
                       + [b for e in cv.get("experience") or [] for b in e.get("bullets") or []]
                       + [i for s in cv.get("extra_sections") or [] for i in s.get("items") or []])
    new_nums = sorted(_numbers(written) - src_nums)
    if new_nums:
        problems.append("Numbers that aren't in your CV: " + ", ".join(new_nums[:8]))
    return problems


SYSTEM = """You are a strict fact-checker for a job application written on behalf of a real person.
You get their real CV (the only source of truth), the facts they stated, and a tailored CV and cover letter
written by someone else. List every claim in the tailored documents that the real CV or stated facts do not
support: a skill, tool, technology, certification, responsibility, achievement, number, employer, title, date,
or level of seniority that isn't there or is overstated.

Allowed (do not list): rewording, reordering, summarising what IS there, using the job ad's words for a skill
the CV genuinely shows, and general statements of interest in the role or employer.
Quote each unsupported claim briefly and say what the CV actually shows. If everything is supported, return
an empty list."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["unsupported"],
          "properties": {"unsupported": {"type": "array", "items": {"type": "string"}}}}


def claude_check(client, cv_blocks, data, profile, model):
    facts = {k: profile.get(k, "") for k in ("citizenship", "work_rights", "security_clearance", "wwcc",
                                              "drivers_licence", "highest_education", "years_experience",
                                              "previous_employers")}
    ask = (f"<stated_facts>\n{json.dumps(facts, ensure_ascii=False)}\n</stated_facts>\n\n"
           f"<tailored_documents>\n{json.dumps({'cv': data.get('cv'), 'cover_letter': data.get('cover_letter')}, ensure_ascii=False)}\n"
           "</tailored_documents>")
    msg = client.messages.create(
        model=model, max_tokens=4000, system=SYSTEM,
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}},
        messages=[{"role": "user", "content": cv_blocks + [{"type": "text", "text": ask}]}])
    out = json.loads(next(b.text for b in msg.content if b.type == "text"))
    return [u for u in out.get("unsupported", []) if u.strip()]

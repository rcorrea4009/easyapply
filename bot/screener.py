"""Screener: should the bot apply to this job at all?

1. Plain-code checks first: your minimum salary and your deal-breakers.
2. Then Claude reads the ad with your facts and CV and decides:
   apply  - go ahead (borderline jobs are applied to)
   skip   - a clear mismatch on a hard requirement (a clearance, licence or citizenship you don't have,
            or a different profession altogether). Shown as "Not a fit" with the reason; you can Apply anyway.
   ask    - a hard requirement depends on a fact the bot doesn't know about you: it asks you once.
Without a working Claude key only the plain-code checks run, and everything else is applied to.
"""
import json
import re

from . import store, tailor

MODEL = "claude-opus-5-5"

SYSTEM = """You screen job ads for one real person before a bot applies for them.
You get the job ad, the person's CV, the facts they have stated about themselves, and lessons learned
from their earlier applications.

Decide:
- "skip" ONLY for a clear mismatch on a hard requirement:
  * the ad requires something the person's facts or CV clearly show they don't have (e.g. "must hold NV1
    clearance" and their clearance is None; "must be an Australian citizen" and they are a permanent resident;
    a licence or registration they clearly lack), or
  * the role is a different profession altogether (e.g. a nursing role for a software tester).
  Wanting more years of experience, a skill they lack, or "highly regarded" items are NOT reasons to skip.
- "ask" when a HARD requirement depends on a fact that is missing (empty) in their facts and the CV doesn't
  settle it. Put each thing to ask in missing_facts as a short question for the person, e.g.
  "Do you hold a current NV1 security clearance?". Never ask about nice-to-haves.
- "apply" otherwise. When unsure between apply and skip, choose apply.

fit_score: 0-100, how well the CV matches the role's main requirements (honest, not flattering).
reasons: 1-4 short plain sentences explaining the decision and score.
must_haves: the 3-8 requirements that matter most in this ad, in the ad's own words, so the CV writer can
address the ones the person really has."""

SCHEMA = {"type": "object", "additionalProperties": False,
          "required": ["decision", "fit_score", "reasons", "must_haves", "missing_facts"],
          "properties": {
              "decision": {"type": "string", "enum": ["apply", "skip", "ask"]},
              "fit_score": {"type": "integer"},
              "reasons": {"type": "array", "items": {"type": "string"}},
              "must_haves": {"type": "array", "items": {"type": "string"}},
              "missing_facts": {"type": "array", "items": {"type": "string"}}}}

FACT_KEYS = ("citizenship", "work_rights", "requires_sponsorship", "security_clearance", "wwcc", "drivers_licence",
             "willing_to_relocate", "highest_education", "years_experience", "notice_period", "salary_expectation",
             "previous_employers", "city", "country")


def yearly(salary_text):
    """'$70,000 – $80,000 per year' -> 80000; '$45 per hour' -> 45*38*52. None when it can't tell."""
    t = (salary_text or "").lower().replace(",", "")
    nums = [float(n) * (1000 if k else 1) for n, k in re.findall(r"\$?\s*(\d+(?:\.\d+)?)\s*(k)?\b", t)]
    nums = [n for n in nums if n >= 10]
    if not nums:
        return None
    top = max(nums)
    if re.search(r"hour|hr\b|p/h|ph\b", t):
        return top * 38 * 52
    if re.search(r"\bday\b|daily|p/d", t):
        return top * 5 * 48
    return top if top >= 1000 else None


def hard_rules(job, description, settings):
    """Plain-code checks. Returns a skip reason, or None."""
    floor = re.sub(r"[^\d.]", "", str(settings.get("min_salary") or ""))
    if floor:
        pay = yearly(job.get("salary"))
        if pay and pay < float(floor):
            return f"Pays about ${pay:,.0f} a year, below your minimum of ${float(floor):,.0f}"
    text = " ".join([job.get("title", ""), job.get("company", ""), description or ""]).lower()
    for word in [w.strip().lower() for w in str(settings.get("dealbreakers") or "").split(",") if w.strip()]:
        if re.search(rf"\b{re.escape(word)}\b", text):
            return f"The ad mentions “{word}”, which is on your deal-breaker list"
    return None


def lessons_text(limit=12):
    """Recent lessons from declined applications (written by the Learner), for the Screener and Writer."""
    data = store._read("lessons.json", {})
    items = (data.get("skill_gaps") or [])[-limit:]
    return "\n".join(f"- {x.get('text', '')} (seen {x.get('count', 1)}x)" for x in items)


def screen(job, description, profile, settings, log=print):
    """Returns {decision, fit_score, reasons, must_haves, missing_facts, by}."""
    why = hard_rules(job, description, settings)
    if why:
        return {"decision": "skip", "fit_score": 0, "reasons": [why], "must_haves": [], "missing_facts": [], "by": "rules"}
    from . import answerer
    if not answerer.available():
        return {"decision": "apply", "fit_score": None, "reasons": ["Claude isn't set up, so only your salary and "
                "deal-breaker rules were checked"], "must_haves": [], "missing_facts": [], "by": "rules"}
    try:
        import anthropic
        facts = {k: profile.get(k, "") for k in FACT_KEYS}
        cv = tailor._cv_source(profile)
        ask = (f"<facts_the_person_stated>\n{json.dumps(facts, indent=1, ensure_ascii=False)}\n"
               "(an empty value means unknown)\n</facts_the_person_stated>\n\n"
               + (f"<lessons_from_earlier_applications>\n{lessons_text()}\n</lessons_from_earlier_applications>\n\n"
                  if lessons_text() else "")
               + f"<job_ad>\nTitle: {job.get('title')}\nCompany: {job.get('company')}\nLocation: {job.get('location')}\n"
               f"Salary: {job.get('salary') or 'not given'}\n\n{(description or '')[:15000]}\n</job_ad>")
        msg = anthropic.Anthropic().messages.create(
            model=MODEL, max_tokens=3000, system=SYSTEM,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": cv + [{"type": "text", "text": ask}]}])
        data = json.loads(next(b.text for b in msg.content if b.type == "text"))
        data["fit_score"] = max(0, min(100, int(data.get("fit_score") or 0)))
        if data["decision"] == "ask" and not data.get("missing_facts"):
            data["decision"] = "apply"   # nothing concrete to ask: don't hold the job up
        data["by"] = "claude"
        return data
    except Exception as e:
        log(f"  Screener: Claude couldn't screen this job ({e.__class__.__name__}) — applying anyway")
        return {"decision": "apply", "fit_score": None, "reasons": [f"Screening failed ({e.__class__.__name__})"],
                "must_haves": [], "missing_facts": [], "by": "error"}

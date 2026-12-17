"""Keep only jobs at the level and in the field you search for, judged by the job title (free, no Claude call).

"graduate software developer, junior qa test" -> only graduate/junior/intern-type titles in software, testing or IT.
Senior, lead, staff and mid-level titles are always dropped when your keywords ask for entry-level roles.
"""
import re

ENTRY = re.compile(r"\b(graduates?|grad|junior|jnr|jr|interns?|internships?|entry[- ]?level|trainees?|cadet(ship)?s?|"
                   r"apprentice(ship)?s?|early[- ]careers?|new[- ]grad|summer (intern|clerk|student)|placement|"
                   r"student|level ?1|associate)\b", re.I)
SENIOR = re.compile(r"\b(senior|snr|sr|lead|leader|principal|principle|manager|head|director|architect|staff|chief|"
                    r"mid|mid[- ]level|intermediate|experienced|expert|level ?[3-9]|ii|iii|iv)\b", re.I)

# words in your keywords -> the job-title words that count as the same field
_FIELD_SYNONYMS = {
    "software": r"software|developer|programmer|engineer(ing)? \(?software|full[- ]?stack|front[- ]?end|back[- ]?end|web|"
                r"application|\.net|java|python|javascript|react|cloud|devops|platform|mobile|ai\b|machine learning",
    "developer": r"developer|programmer|software|full[- ]?stack|front[- ]?end|back[- ]?end|web",
    "programmer": r"programmer|developer|software",
    "test": r"test|tester|testing|qa\b|quality (assurance|engineer|analyst)|automation",
    "tester": r"test|tester|testing|qa\b|quality (assurance|engineer|analyst)|automation",
    "qa": r"qa\b|test|tester|testing|quality (assurance|engineer|analyst)",
    "it": r"\bit\b|ict|technology|technical|systems|support|service ?desk|helpdesk|infrastructure|network|cyber|security",
    "data": r"data|analytics|analyst|bi\b|reporting|machine learning|ai\b",
}
_IT_WIDE = r"\bict\b|\bit\b|technology|digital|technical analyst|analyst programmer|data (engineer|analyst|scientist)"
_STOP = {"graduate", "grad", "junior", "jnr", "intern", "internship", "entry", "level", "trainee", "role", "roles",
         "job", "jobs", "and", "or", "the", "a", "in", "of", "for", "program", "programme"}


def wants_entry_level(keywords):
    return bool(ENTRY.search(keywords or ""))


def field_pattern(keywords):
    """A regex of title words that match the field(s) in your keywords, or None to accept any field."""
    words = {w for w in re.findall(r"[a-z.+#]+", (keywords or "").lower()) if w not in _STOP and len(w) > 1}
    if not words:
        return None
    parts = [_FIELD_SYNONYMS.get(w, re.escape(w)) for w in sorted(words)]
    if any(w in _FIELD_SYNONYMS for w in words):
        parts.append(_IT_WIDE)
    return re.compile("|".join(f"(?:{p})" for p in parts), re.I)


def check(title, keywords):
    """(True, "") if the title fits, else (False, the reason in plain words)."""
    t = title or ""
    entry = wants_entry_level(keywords)
    if entry and SENIOR.search(t):
        return False, "a senior / lead / mid-level role, not a junior or graduate one"
    if entry and not ENTRY.search(t):
        return False, "the title doesn't say graduate, junior, intern or trainee"
    fp = field_pattern(keywords)
    if fp and not fp.search(t):
        return False, "not in the field you search for"
    return True, ""

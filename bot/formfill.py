"""Generic form filler: reads every visible field on a page (or inside a dialog),
works out what it is asking from its label, and fills it from your profile.

Works on Seek Quick Apply, LinkedIn Easy Apply, and most company career sites.
Fields it can't answer are returned so the UI can show them to you.
"""
import re

from . import answerer

# JS that finds visible, fillable fields and tags each with data-jb-idx.
_COLLECT_JS = r"""
(root) => {
  root = root || document;
  const vis = el => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    if ((r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none')
        || (el.type === 'radio' || el.type === 'checkbox' || el.type === 'file')) return true;
    // a styled drop-down: the real <select> is hidden and a widget is drawn next to it ("Please Select ▾")
    if (el.tagName === 'SELECT' && el.options.length > 1 && el.parentElement) {
      const pr = el.parentElement.getBoundingClientRect();
      return pr.width > 0 && pr.height > 0 && getComputedStyle(el.parentElement).visibility !== 'hidden';
    }
    return false;
  };
  const txt = el => (el ? (el.innerText || el.textContent || '') : '').replace(/\s+/g, ' ').trim();
  // placeholder words that aren't the question ("Select...", "Choose one", "Search")
  const generic = t => /^(select|choose|please (select|choose)|search|type to search|start typing|--)\b.*$/i.test(t || '') ||
                       /^[\s.…-]*$/.test(t || '');
  const nearbyQuestion = el => {
    // the closest label / heading above the box (sites like Greenhouse don't link them to the box)
    let p = el.parentElement;
    for (let i = 0; i < 6 && p; i++, p = p.parentElement) {
      for (const c of p.querySelectorAll('label, legend, [class*=label i], [id*=label i], h2, h3, h4, h5, p')) {
        if (c.contains(el) || c.querySelector('input, textarea, select')) continue;
        if (c.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) {
          const t = txt(c);
          if (t && !generic(t) && t.length < 300) return t;
        }
      }
    }
    return '';
  };
  const labelOf = el => {
    let parts = [];
    if (el.labels && el.labels.length) parts.push(txt(el.labels[0]));
    if (el.getAttribute('aria-label')) parts.push(el.getAttribute('aria-label'));
    const lb = el.getAttribute('aria-labelledby');
    if (lb) lb.split(/\s+/).forEach(id => { const n = document.getElementById(id); if (n) parts.push(txt(n)); });
    parts = parts.filter(t => !generic(t));
    if (!parts.length) {
      const q = nearbyQuestion(el);
      if (q) parts.push(q);
    }
    if (!parts.length) {
      // walk up looking for nearby question text, minus the placeholder
      let p = el.parentElement;
      for (let i = 0; i < 4 && p; i++, p = p.parentElement) {
        const t = txt(p).replace(el.placeholder || '\u0000', '').trim();
        if (t && !generic(t) && t.length < 300) { parts.push(t); break; }
      }
    }
    if (el.placeholder && !generic(el.placeholder)) parts.push(el.placeholder);
    parts.push(el.name || '', el.id || '');
    return parts.filter(Boolean).join(' | ').slice(0, 400);
  };
  const groupQuestion = el => {
    const fs = el.closest('fieldset');
    if (fs) { const lg = fs.querySelector('legend'); if (lg) return txt(lg); return txt(fs).slice(0, 300); }
    const rg = el.closest('[role=radiogroup]');
    if (rg) {
      const lb = rg.getAttribute('aria-labelledby');
      if (lb) { const n = document.getElementById(lb); if (n) return txt(n); }
      if (rg.getAttribute('aria-label')) return rg.getAttribute('aria-label');
      return txt(rg.parentElement).slice(0, 300);
    }
    let p = el.parentElement;
    for (let i = 0; i < 5 && p; i++, p = p.parentElement) {
      if (p.querySelectorAll(`input[name="${CSS.escape(el.name)}"]`).length > 1) return txt(p).slice(0, 300);
    }
    return el.name || '';
  };
  let out = [], idx = Number(window.__jbIdx || 0);
  const els = root.querySelectorAll('input, textarea, select');
  const radioGroups = {};
  for (const el of els) {
    const type = (el.type || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(type)) continue;
    if (el.disabled || !vis(el)) continue;
    // passwords are filled only from your .env by the sign-in code — never treated as a question
    if (type === 'password') continue;
    // robot traps ("This input is for robots only") — filling these gets the application flagged as a bot
    if (el.getAttribute('data-automation-id') === 'beecatcher' ||
        /robots? only|leave (this|it)( field| box)? (blank|empty)|do not (fill|enter)|honeypot/i.test(labelOf(el))) continue;
    if (!el.dataset.jbIdx) el.dataset.jbIdx = String(idx++);
    const required = el.required || el.getAttribute('aria-required') === 'true';
    if (type === 'radio') {
      const key = el.name || ('_r' + el.dataset.jbIdx);
      if (!radioGroups[key]) {
        radioGroups[key] = { kind: 'radio', name: key, label: groupQuestion(el), options: [], checked: false, required };
        out.push(radioGroups[key]);
      }
      radioGroups[key].options.push({ idx: el.dataset.jbIdx, text: labelOf(el).split(' | ')[0] || el.value });
      if (el.checked) radioGroups[key].checked = true;
      if (required) radioGroups[key].required = true;
      continue;
    }
    const ctxOf = el => {
      let p = el.parentElement;
      for (let i = 0; i < 6 && p; i++, p = p.parentElement) {
        const t = txt(p);
        if (t.length > 15) return t.slice(0, 250);
      }
      return '';
    };
    const f = { accept: el.getAttribute('accept') || '', context: type === 'file' ? ctxOf(el) : '',
                kind: el.tagName.toLowerCase() === 'select' ? 'select' : (type === 'checkbox' ? 'checkbox' : (type === 'file' ? 'file' : (el.tagName.toLowerCase() === 'textarea' ? 'textarea' : 'text'))),
                type, idx: el.dataset.jbIdx, label: labelOf(el), value: el.value || '', checked: !!el.checked, required,
                readonly: !!el.readOnly };
    if (f.kind === 'select') {
      f.options = Array.from(el.options).map(o => ({ value: o.value, text: o.text.trim() }));
      const sel = el.options[el.selectedIndex];
      // "Not Specified" (Taleo) / "--" are placeholders too, even though they carry a value like -1000
      f.value = (sel && sel.value && sel.value !== '-1000' &&
                 !/select|choose|please|not specified|^\s*-+\s*$|^none selected$/i.test(sel.text)) ? sel.value : '';
    }
    out.push(f);
  }
  // Tick-boxes under one question ("Which practice(s) are you interested in?") form a multiple-choice question.
  // They often have different names, so group them by the smallest box on the page that holds two or more.
  const groups = new Map();
  for (const f of out) {
    if (f.kind !== 'checkbox') continue;
    const el = root.querySelector(`[data-jb-idx="${f.idx}"]`);
    let p = el && el.parentElement;
    while (p && p !== document.body && p.querySelectorAll('input[type=checkbox]').length < 2) p = p.parentElement;
    if (!p || p === document.body) continue;
    if (!groups.has(p)) groups.set(p, []);
    groups.get(p).push({ idx: f.idx, text: (f.label || '').split(' | ')[0], checked: f.checked, required: f.required });
  }
  for (const [box, opts] of groups) {
    if (opts.length < 2) continue;
    // skip a question the site hides for now (judge by the options' labels: styled tick-boxes are often 0×0)
    const shown = opts.some(o => {
      const e = root.querySelector(`[data-jb-idx="${o.idx}"]`);
      const t = (e && e.labels && e.labels[0]) || e;
      const r = t ? t.getBoundingClientRect() : { width: 0, height: 0 };
      return r.width > 0 && r.height > 0 && getComputedStyle(t).visibility !== 'hidden';
    });
    if (!shown) continue;
    const q = nearbyQuestion(box) || '';
    if (!q) continue;
    out.push({ kind: 'checkgroup', label: q, options: opts, checked: opts.some(o => o.checked),
               required: opts.some(o => o.required) || /\*/.test(q) });
  }
  window.__jbIdx = idx;
  return out;
}
"""

YES = "Yes"
# tick-box groups the bot never answers for you
_NO_TICK = (r"agree|consent|terms|privacy|policy|declar|acknowledg|marketing|newsletter|subscri|notif|"
            r"job alert|sms|remember (me|username)|keep me|send me|receive")
NO = "No"


def _ctx(profile, job):
    d = dict(profile)
    d["full_name"] = f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip()
    d["job_title"] = (job or {}).get("title", "the advertised")
    d["company"] = (job or {}).get("company", "your company")
    d["_portal"] = (job or {}).get("portal", "")
    return d


def _heard_about(c):
    """'How did you hear about us?': the job site the job came from."""
    return {"seek": "Seek", "linkedin": "LinkedIn"}.get(c.get("_portal"), "Job board")


_YESNO_Q = re.compile(r"^(are|do|does|have|has|is|will|would|can|did)\b|\b(yes ?/ ?no)\b")


def _yes_no_or(value, yes, ctx):
    """Yes/No for a yes-no question, else the stored value itself (for a drop-down of choices)."""
    if not value:
        return None
    return ("Yes" if yes else "No") if _YESNO_Q.search(ctx.get("_label", "")) else value


def _citizenship(c):
    cz, q = (c.get("citizenship") or "").lower(), c.get("_label", "")
    if not cz:
        return None
    if not _YESNO_Q.search(q):
        return c["citizenship"]                    # "What is your citizenship status?" -> pick from the list
    asks_pr = "permanent" in q
    country = next((k for k in ("australia", "new zealand") if k in q), None)
    is_cit = "citizen" in cz and (country is None or country.split()[0] in cz)
    is_pr = "permanent" in cz
    return "Yes" if is_cit or (asks_pr and is_pr) else "No"


def _clearance(c):
    v = (c.get("security_clearance") or "").strip()
    return _yes_no_or(v, v.lower() not in ("none", "no", ""), c)


def _prev_worker(c):
    """'Have you previously worked for X?': from your list of past employers, else your CV text."""
    co = (c.get("company") or "").strip().lower()
    past = [p.strip().lower() for p in (c.get("previous_employers") or "").split(",") if p.strip()]
    if co and past:
        return "Yes" if any(co in p or p in co for p in past) else "No"
    cv = c.get("master_cv_text") or ""
    if not cv or (co or "zzz") in cv.lower():
        return None   # not known, or the CV mentions them: details matter, so Claude / you decide
    return "No"


def _fmt(text, ctx):
    try:
        return text.format(**ctx)
    except Exception:
        return text


# (regex on lower-cased label, answer key or callable). First match wins.
RULES = [
    (r"first\s*name|given\s*name|fname", "first_name"),
    (r"last\s*name|surname|family\s*name|lname", "last_name"),
    (r"full\s*name|^name\b|your name|legal name", "full_name"),
    (r"e-?mail", "email"),
    (r"country (phone |calling |dial(l?ing)? )?code|dial(l?ing)? code|calling code|phone code|country prefix",
     lambda c: dial_code(c.get("country"))),
    (r"extension|\bext\b", None),  # leave phone extensions blank
    # a street address or visa details aren't in your details: leave them to Claude / you, never "Wellington" / "Yes"
    (r"street|house (no|number)|address line|unit number|visa (type|sub ?class|number|expiry|grant)", None),
    # e.g. Workday's "Phone Device Type" drop-down: Mobile / Landline
    (r"(phone|device) (device )?type|type of (phone|number)", lambda c: "Mobile"),
    # "Have you previously worked for Accenture?": No, unless that company is in the CV text you saved
    # (then it's left to Claude / you, as the details matter)
    (r"(previously|ever|before) (worked|been employed|employed)|former (employee|worker)|worked (for|at|with) (us|\w+) before|previous worker",
     _prev_worker),
    (r"phone|mobile|contact number|telephone", "phone"),
    (r"post\s*code|postal|zip", "postcode"),
    (r"where are you (located|based)|are you based (near|in)|where do you (currently )?live",
     lambda c: f"I'm based in {c.get('city')}" if c.get("city") else None),
    (r"place of residence|city of residence|where do you reside",
     lambda c: ", ".join(x for x in (c.get("city"), c.get("country")) if x) or None),
    (r"residen(cy|t|tial) (status|type)|residency\b", lambda c: c.get("citizenship") or None),
    (r"country", "country"),
    (r"city|suburb|town|location|where do you live|address", "city"),
    (r"linkedin", "linkedin_url"),
    (r"website|portfolio|github|personal site", "website"),
    (r"headline|current title|job title", "headline"),
    (r"cover\s*letter|message to (the )?(hiring|employer)|why .*(interested|apply|role)|motivation", "cover_letter"),
    (r"summary|about you|tell us about yourself", "summary"),
    (r"salary|remuneration|expected (pay|compensation|rate)|pay expectation|desired pay", "salary_expectation"),
    (r"notice period|when can you start|start date|availability to start|available to start", "notice_period"),
    (r"sponsor", "requires_sponsorship"),
    (r"citizen", _citizenship),
    (r"security clearance|clearance (level|status)|\b(nv1|nv2|baseline|agsva)\b", _clearance),
    (r"working with (children|vulnerable)|\bwwcc\b|blue card", lambda c: _yes_no_or(c.get("wwcc"), (c.get("wwcc") or "").lower().startswith("y"), c)),
    (r"highest (level of )?(education|qualification|degree)", "highest_education"),
    (r"\bgender\b|\bsex\b", lambda c: c.get("gender") or None),
    (r"aboriginal|torres strait|indigenous|first nations|m[aā]ori", lambda c: c.get("indigenous") or None),
    (r"disabilit", lambda c: c.get("disability") or None),
    (r"right to work|work rights|legally (authori[sz]ed|entitled|able)|authori[sz]ed to work|eligib|"
     r"citizen|permanent resident|visa", "work_rights"),
    (r"driver'?s? licen[cs]e|driving licen[cs]e|own (a )?(car|vehicle)", "drivers_licence"),
    (r"relocat", "willing_to_relocate"),
    (r"police check|background check|criminal (history|record) check|willing to undergo", lambda c: YES),
    (r"criminal|convict(ed|ion)|offen[cs]es?\b", lambda c: c.get("criminal_record") or None),
    (r"years|how (many|much) experience|experience do you have", "years_experience"),
    (r"commute|travel to|comfortable (working|commuting)", lambda c: YES),
    (r"hear about|how did you find|come across|where did you (see|find)|source of (application|referral)", _heard_about),
]

_PHONE_CODE = re.compile(r"country (phone |calling |dial(l?ing)? )?code|dial(l?ing)? code|calling code|phone code|country prefix")
# placeholder choices in drop-downs (never an answer)
_PLACEHOLDER = r"^(select|choose|please|no selection|none selected|not selected|not specified|-+)"


_DIAL = {"australia": "61", "new zealand": "64", "united kingdom": "44", "united states": "1", "canada": "1",
         "ireland": "353", "india": "91", "philippines": "63", "singapore": "65", "south africa": "27"}


def dial_code(country):
    """'New Zealand' -> 'New Zealand (+64)' (matches drop-downs like Workday's; plain boxes get just '+64')."""
    c = (country or "").strip()
    code = _DIAL.get(c.lower())
    return f"{c} (+{code})" if code else None


def qkey(q):
    """A question as a lookup key: lower case, no '*', no punctuation, single spaces
    ("Notice period*" and "notice period?" are the same question)."""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s$%/&'-]", " ", (q or "").lower())).strip()


def _as_dial(answer, country):
    """'+64' / '64' -> 'New Zealand (+64)', so search drop-downs (which list countries) can find it."""
    m = re.fullmatch(r"\s*\+?\s*(\d{1,4})\s*", answer or "")
    if not m:
        return answer
    code = m.group(1)
    if _DIAL.get((country or "").strip().lower()) == code:
        return dial_code(country)
    name = next((k for k, v in _DIAL.items() if v == code), None)
    return f"{name.title()} (+{code})" if name else answer


def answer_for(label, profile, job=None):
    """Return the answer string for a question label, or None if we don't know."""
    ctx = _ctx(profile, job)
    low = (label or "").lower()
    ctx["_label"] = low
    qk = qkey(low)
    best = None   # the most specific saved answer wins ("Country Phone Code" over "Country")
    for item in profile.get("custom_answers") or []:
        m = qkey(item.get("match") or "")
        if re.search(r"pass ?word|passcode|\bpin\b", m):
            continue  # saved passwords are never typed into question boxes (or logged)
        if m and m in qk and (best is None or len(m) > best[0]):
            best = (len(m), item)
    if best:
        ans = _fmt(best[1].get("answer", ""), ctx)
        return _as_dial(ans, profile.get("country")) if _PHONE_CODE.search(low) else ans
    for pat, key in RULES:
        if re.search(pat, low):
            if key is None:
                return None
            val = key(ctx) if callable(key) else ctx.get(key, "")
            val = _fmt(str(val or ""), ctx)
            return val or None
    return None


def _num(s):
    m = re.search(r"\d+(\.\d+)?", (s or "").replace(",", ""))
    return float(m.group()) if m else None


def pick_option(options, answer):
    """Pick the best option (list of dicts with 'text') for an answer string."""
    if not answer:
        return None
    a = answer.strip().lower()
    texts = [(o, (o.get("text") or "").strip().lower()) for o in options]
    texts = [(o, t) for o, t in texts if t and not re.match(_PLACEHOLDER, t)]
    for o, t in texts:
        if t == a:
            return o
    for o, t in texts:
        if t.startswith(a) or a.startswith(t):
            return o
    # Yes/No style
    # "Yes, I agree" / "no thanks" count as yes / no
    if re.match(r"^(yes|y|true|i agree|i consent|i accept|agree)\b", a):
        for o, t in texts:
            if re.match(r"^(yes|i am|i do|i have|i can|i'm|true|i agree|i consent|i accept|agree|accept)\b", t):
                return o
    if re.match(r"^(no|n|false|i do not|i don't|i disagree|decline)\b", a):
        for o, t in texts:
            if re.match(r"^(no|i am not|i don't|i do not|i won't|false|i disagree|i do not consent|decline)\b", t):
                return o
    # Numbers / ranges ("3" -> "2-4 years", "3+ years", "more than 2")
    n = _num(a)
    if n is not None:
        best = None
        for o, t in texts:
            # "$70,000 - $80,000" -> 70000, 80000; "70k" -> 70000
            nums = [float(x) * (1000 if k else 1)
                    for x, k in re.findall(r"(\d+(?:\.\d+)?)\s*(k\b)?", t.replace(",", ""))]
            if not nums:
                continue
            if len(nums) >= 2 and nums[0] <= n <= nums[1]:
                return o
            if ("+" in t or "more" in t or "over" in t or "above" in t) and n >= nums[0]:
                best = o
            elif ("less" in t or "under" in t or "below" in t) and n < nums[0]:
                best = best or o
            elif len(nums) == 1 and nums[0] == n:
                return o
        if best:
            return best
    for o, t in texts:
        if a in t:
            return o
    return None


def _is_search_dropdown(box):
    """A text box that only accepts a choice from a pop-up list (combobox / Workday prompt)."""
    try:
        return box.evaluate("""el => el.getAttribute('role') === 'combobox' || !!el.getAttribute('aria-autocomplete') ||
            ['listbox', 'true'].includes(el.getAttribute('aria-haspopup')) || el.hasAttribute('list') ||
            /searchBox|prompt/i.test(el.getAttribute('data-automation-id') || '') ||
            // Workday's search-and-pick boxes
            !!el.closest('[data-uxi-widget-type=selectinput], [data-uxi-widget-type=multiselect], ' +
                         '[data-automation-id*=multiSelect i], [data-automation-id*=multiselect i], [data-automation-id*=prompt i]')""")
    except Exception:
        return False


_OPTION_SEL = "[role=option]:visible, [data-automation-id=promptOption]:visible, [data-automation-id=menuItem]:visible"

# question -> the choices it offers, so the Jobs tab can show a drop-down instead of a typing box
SEEN_OPTIONS = {}


def _remember_options(question, texts):
    texts = [t for t in dict.fromkeys(t.strip() for t in texts)
             if t and not re.match(_PLACEHOLDER, t, re.I)]
    if texts:
        SEEN_OPTIONS[question] = texts[:60]


def _peek_dropdown(page, box):
    """Open a drop-down just to read its choices, then close it."""
    try:
        box.click(timeout=4000)
        page.wait_for_timeout(900)
        texts = page.locator(_OPTION_SEL).all_inner_texts()[:60]
        page.keyboard.press("Escape")
        return texts
    except Exception:
        return []


# second-level choices, best first, for lists like Workday's "How did you hear about us?" › "Job Sites" › …
_SUB_PREFER = [r"\bseek\b", r"job ?(board|site)s?", r"online|internet|website", r"other"]


def _pick_sub_option(page, before, answer):
    """Workday opens a second list after some choices (e.g. "Job Sites" › "SEEK"). Pick from it, or return None."""
    try:
        opts = page.locator(_OPTION_SEL)
        texts = [t.strip() for t in opts.all_inner_texts()[:50]]
    except Exception:
        return None
    if not texts or set(texts) <= set(before):
        return None   # no new list (a tick-list stays open with the same choices): nothing to do
    choices = [(i, t) for i, t in enumerate(texts) if t and not re.match(_PLACEHOLDER, t, re.I)]
    a = (answer or "").lower()
    pick = next(((i, t) for i, t in choices if t.lower() == a), None)
    for pat in _SUB_PREFER[:1] + [re.escape(a)] * bool(a) + _SUB_PREFER[1:]:   # SEEK first: that's where the jobs come from
        pick = pick or next(((i, t) for i, t in choices if re.search(pat, t, re.I)), None)
    if not pick:
        return None
    try:
        opts.nth(pick[0]).click()
        page.wait_for_timeout(800)
        return pick[1]
    except Exception:
        return None


def _pick_from_dropdown(page, box, answer):
    """Type the answer into a search drop-down and click the best matching option. Returns its text or None."""
    query = re.sub(r"\s*\(\+\d+\)$", "", answer)  # search "New Zealand", not "New Zealand (+64)"
    for attempt in (query, answer):
        try:
            box.click(timeout=5000)
            try:
                box.fill("", timeout=3000)
            except Exception:
                pass
            page.keyboard.type(attempt, delay=30)  # type wherever the focus went (works for read-only lookalikes too)
            page.wait_for_timeout(1200)
            if not page.locator(_OPTION_SEL).count():
                page.keyboard.press("Enter")
                page.wait_for_timeout(1500)
            opts = page.locator(_OPTION_SEL)
            texts = [{"text": t.strip(), "i": i} for i, t in enumerate(opts.all_inner_texts()[:50])]
            # Only an option that really matches the answer (no loose number guessing: "5024" must never pick "+64")
            a, q = answer.lower().strip(), query.lower().strip()
            best = next((t for t in texts if t["text"].lower() in (a, q)), None) or \
                next((t for t in texts if t["text"].lower().startswith(q) or q.startswith(t["text"].lower())), None) or \
                next((t for t in texts if q in t["text"].lower()), None)
            if not best and re.match(r"^(yes|no|i agree|i consent|i accept|i do not|i don't|agree|decline)\b", a):
                best = pick_option(texts, answer)  # "Yes, I agree" -> "I agree to my data being kept…"
            if best:
                opts.nth(best["i"]).click()
                page.wait_for_timeout(800)
                sub = _pick_sub_option(page, [t["text"] for t in texts], answer)
                return f"{best['text']} › {sub}" if sub else best["text"]
        except Exception:
            pass
    try:
        page.keyboard.press("Escape")
    except Exception:
        pass
    return None


# Eploy's search-and-pick boxes (FDM: "Please Select  [Select]"): the list only exists after clicking Select
_PICKER_JS = r"""() => Array.from(document.querySelectorAll('.itemPicker-cntr'))
  .map((c, i) => { c.dataset.jbPicker = i; const h = c.querySelector('input[type=hidden][id$=hdnValue]');
    const f = c.closest('fieldset'), l = f && f.querySelector('legend');
    return {i, label: (l ? l.innerText : '').replace(/\s+/g, ' ').trim(), shown: c.getBoundingClientRect().width > 0,
            empty: !h || !h.value || h.value === '0'}; })
  .filter(p => p.shown && p.empty && p.label)"""


def _click(loc):
    try:
        loc.click(timeout=4000)
    except Exception:
        loc.evaluate("e => e.click()")  # something (a banner, another open list) is covering it


def _fill_pickers(page, profile, job, log):
    """Fill search-and-pick boxes. Returns the questions still unanswered."""
    left = []
    try:
        pickers = page.evaluate(_PICKER_JS)
    except Exception:
        return left
    for p in pickers:
        label = p["label"].lstrip("*✱ ").strip()
        c = page.locator(f"[data-jb-picker='{p['i']}']")
        opts = c.locator("li[role=option]:visible")
        try:
            box = c.locator("input.its-c-dropdown__input").first
            for trigger in ("[id$=_lblChange]", "[id$=_btnChange]", "[id$=SelectButton]", ".itemPicker__placeholder-text"):
                t = c.locator(trigger).first
                if t.count():
                    _click(t)
                    page.wait_for_timeout(1200)
                    if box.is_visible() or opts.count():
                        break
            texts = [t.strip() for t in opts.all_inner_texts()]
            _remember_options(label, texts)
            ans = answer_for(label, profile, job)
            if not ans:
                # a short list (years) goes to Claude as choices; a long one (every university) as a free answer
                ans = answerer.answer(label, texts if len(texts) < 150 else None, log=log)
            picked = None
            if ans and ans not in texts:
                for query in dict.fromkeys([ans, max(ans.split(), key=len)]):
                    box.fill(query)
                    page.wait_for_timeout(1800)
                    texts = [t.strip() for t in opts.all_inner_texts()]
                    if texts:
                        break
                exact = next((t for t in texts if t.lower() == ans.lower()), None)
                ans = exact or (answerer.answer(label, texts, log=log) if texts else None)
            if ans and ans in texts:
                _click(opts.nth(texts.index(ans)))
                page.wait_for_timeout(1000)
                picked = ans
            if picked:
                log(f"  {label} -> {picked}")
                continue
            page.keyboard.press("Escape")
        except Exception as e:
            log(f"  could not fill '{label}': {e.__class__.__name__}")
        left.append(label)
    return left


def _sig(f):
    # by question, not by box number: some sites (Dayforce) redraw their boxes, which renumbers them
    return (f["kind"], (f.get("label") or "").split(" | ")[0][:80] or f.get("idx"))


def fill_fields(page, profile, job=None, root_selector=None, log=print, strict=False, _depth=0, _seen=None, _done=None):
    """Fill everything we can. Returns list of unanswered question labels (required ones).
    strict=True treats every question as required - for forms (like SEEK's) that insist on answers
    without marking the questions as required."""
    root = page.locator(root_selector).first if root_selector else None
    handle = root.element_handle() if root is not None and root.count() else None
    fields = page.evaluate(_COLLECT_JS, handle)
    if strict:
        for f in fields:
            if f["kind"] in ("text", "textarea", "select", "radio", "checkgroup"):
                f["required"] = True
    unanswered = []
    scope = page
    shown = log

    def log(msg):
        # remember what was just filled, so Claude can tell which section a later box is in
        m = re.match(r"^\s+(?:Claude answered: )?(.+?) -> (.+)$", msg)
        if m and not msg.lstrip().startswith(("uploaded", "Claude answered")):
            answerer.recent.append((m.group(1)[:80], m.group(2)[:80]))
        shown(msg)

    def el(idx):
        return scope.locator(f'[data-jb-idx="{idx}"]').first

    uploaded = set()
    done = set() if _done is None else _done  # questions already answered (shared with follow-up passes)
    for f in fields:
        label = f.get("label", "")
        short = label.split(" | ")[0][:120]
        if f["kind"] != "file" and short in done:
            continue  # a hidden twin of a drop-down we already answered (Greenhouse has one per question)
        if "*" in short or "✱" in short:
            f["required"] = True  # many sites only mark required questions with a star in the label
        missing = len(unanswered)
        try:
            if f["kind"] == "file":
                low = label.lower()
                both = low + " " + (f.get("context") or "").lower()
                accept = (f.get("accept") or "").lower()
                # Never put a CV into a photo / avatar / image box
                if re.search(r"photo|avatar|picture|headshot|image|profile pic", low) or \
                        (accept and all(a.strip().startswith(("image/", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic"))
                                        for a in accept.split(",") if a.strip())):
                    continue
                if not profile.get("_upload_files", True):
                    continue
                rp, cp = profile.get("resume_path"), profile.get("cover_letter_path")
                if re.search(r"cover", low) or (re.search(r"cover", both) and not re.search(r"resum|\bcv\b", low)):
                    if cp and "cover" not in uploaded:
                        el(f["idx"]).set_input_files(cp)
                        uploaded.add("cover")
                        log(f"  uploaded cover letter -> {short}")
                elif rp and "resume" not in uploaded and (
                        re.search(r"resum|\bcv\b|curriculum", both)
                        or re.search(r"upload|attach|file", low)):
                    el(f["idx"]).set_input_files(rp)
                    uploaded.add("resume")
                    log(f"  uploaded resume -> {short}")
                continue

            if f["kind"] == "radio":
                if f.get("checked"):
                    continue
                ans = answer_for(label, profile, job)
                opt = pick_option(f["options"], ans) if ans else None
                if not opt:
                    ans = answerer.answer(short, [o["text"] for o in f["options"]], log=log)
                    opt = pick_option(f["options"], ans) if ans else None
                if opt:
                    try:
                        el(opt["idx"]).check(force=True, timeout=5000)
                    except Exception:
                        # custom-built Yes/No buttons (e.g. Workday): click the option itself, then its label text
                        try:
                            el(opt["idx"]).click(force=True, timeout=5000)
                        except Exception:
                            # this option's own label (never a "Yes" belonging to another question)
                            el(opt["idx"]).evaluate("e => ((e.labels && e.labels[0]) || e.parentElement).click()")
                    log(f"  {short} -> {opt['text']}")
                else:
                    _remember_options(short, [o["text"] for o in f["options"]])
                    unanswered.append(short)
                continue

            if f["kind"] == "checkbox":
                continue  # never tick consent/terms boxes for you

            if f["kind"] == "checkgroup":
                texts = [o["text"] for o in f["options"]]
                # consent / marketing / job-alert groups are never ticked for you
                if f.get("checked") or re.search(_NO_TICK, short + " " + " ".join(texts), re.I):
                    continue
                ans = answer_for(label, profile, job) or answerer.answer(short, texts, log=log, multi=True)
                picks = [o for part in re.split(r"\s*[|;]\s*", ans or "") if part
                         for o in [pick_option(f["options"], part)] if o]
                for o in {o["idx"]: o for o in picks}.values():
                    el(o["idx"]).check(force=True, timeout=5000)
                if picks:
                    log(f"  {short} -> {' | '.join(o['text'] for o in picks)[:60]}")
                elif f.get("required"):
                    _remember_options(short, texts)
                    unanswered.append(short)
                continue

            if f["kind"] == "select":
                if f.get("value"):
                    continue
                ans = answer_for(label, profile, job)
                opt = pick_option(f["options"], ans) if ans else None
                if not opt and f.get("required"):
                    ans = answerer.answer(short, [o["text"] for o in f["options"]], log=log)
                    opt = pick_option(f["options"], ans) if ans else None
                if opt:
                    try:
                        el(f["idx"]).select_option(value=opt["value"], timeout=5000)
                    except Exception:
                        # a hidden <select> behind a styled widget: set it directly and tell the page it changed
                        el(f["idx"]).evaluate("(e, v) => { e.value = v; e.dispatchEvent(new Event('change', {bubbles: true})); }",
                                              opt["value"])
                    log(f"  {short} -> {opt['text']}")
                elif f.get("required"):
                    _remember_options(short, [o["text"] for o in f["options"]])
                    unanswered.append(short)
                continue

            # text / textarea
            if (f.get("value") or "").strip():
                continue
            ans = answer_for(label, profile, job)
            if not ans and f.get("required") and answerer.available():
                box = el(f["idx"])
                if _is_search_dropdown(box) or f.get("readonly"):
                    choices = _peek_dropdown(page, box)
                    ans = answerer.answer(short, choices, log=log) if choices else None
                else:
                    ans = answerer.answer(short, None, log=log)
            if ans:
                if f.get("type") == "number":
                    n = _num(ans)
                    ans = str(int(n)) if n is not None else ans
                box = el(f["idx"])
                if _is_search_dropdown(box):
                    # Type to search, then click the matching option (Workday-style "prompt" fields).
                    picked = _pick_from_dropdown(page, box, ans)
                    if picked:
                        log(f"  {short} -> {picked[:40]}")
                    elif f.get("required"):
                        _remember_options(short, _peek_dropdown(page, box))
                        unanswered.append(short)
                    continue
                m = re.match(r"^.+ \((\+\d+)\)$", ans)  # a dial code going into a plain text box
                plain = m.group(1) if m else ans
                if page.locator(_OPTION_SEL).count():
                    page.keyboard.press("Escape")  # close a list left open by the previous box
                    page.wait_for_timeout(300)
                open_before = page.locator(_OPTION_SEL).count()
                try:
                    box.fill(plain, timeout=5000)
                except Exception:
                    # some drop-downs refuse plain filling (e.g. Greenhouse's country box): search and pick instead
                    picked = _pick_from_dropdown(page, box, ans)
                    if picked:
                        log(f"  {short} -> {picked[:40]}")
                    elif f.get("required"):
                        _remember_options(short, _peek_dropdown(page, box))
                        unanswered.append(short)
                    continue
                page.wait_for_timeout(400)
                if page.locator(_OPTION_SEL).count() > open_before:
                    # a list popped up, so it's a drop-down after all (e.g. Workday prompts): pick from it
                    picked = _pick_from_dropdown(page, box, ans)
                    if picked:
                        log(f"  {short} -> {picked[:40]}")
                        continue
                log(f"  {short} -> {plain[:40]}{'…' if len(plain) > 40 else ''}")
            elif f.get("required"):
                box = el(f["idx"])
                if _is_search_dropdown(box) or f.get("readonly"):
                    _remember_options(short, _peek_dropdown(page, box))
                unanswered.append(short)
        except Exception as e:  # keep going on any single-field error
            log(f"  could not fill '{short}': {e.__class__.__name__}")
            if f.get("required"):
                unanswered.append(short)
        finally:
            if len(unanswered) == missing and f["kind"] in ("text", "textarea", "select", "radio", "checkgroup"):
                done.add(short)
    unanswered = [q for q in dict.fromkeys(unanswered) if q not in done]
    # Answers often reveal follow-up questions ("attended university? Yes" -> "Which university?"): fill those too
    seen = (_seen or set()) | {_sig(f) for f in fields}
    if _depth < 3 and done:
        page.wait_for_timeout(800)
        try:
            new = [f for f in page.evaluate(_COLLECT_JS, handle) if _sig(f) not in seen and f["kind"] != "checkbox"]
        except Exception:
            new = []
        if new:
            more = fill_fields(page, profile, job, root_selector, log=shown, strict=strict, _depth=_depth + 1, _seen=seen, _done=done)
            # a box that failed the first time but was filled on the follow-up pass is answered
            unanswered = [q for q in dict.fromkeys(unanswered + more) if q not in done]
    if _depth == 0:
        unanswered = list(dict.fromkeys(unanswered + _fill_pickers(page, profile, job, log)))
    # a question answered through one of its boxes is answered, even if a twin box was listed first
    return unanswered

"""Generic form filler: reads every visible field on a page (or inside a dialog),
works out what it is asking from its label, and fills it from your profile.

Works on Seek Quick Apply, LinkedIn Easy Apply, and most company career sites.
Fields it can't answer are returned so the UI can show them to you.
"""
import re

# JS that finds visible, fillable fields and tags each with data-jb-idx.
_COLLECT_JS = r"""
(root) => {
  root = root || document;
  const vis = el => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return (r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none')
        || (el.type === 'radio' || el.type === 'checkbox' || el.type === 'file');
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
      f.value = (sel && sel.value && !/select|choose|please/i.test(sel.text)) ? sel.value : '';
    }
    out.push(f);
  }
  window.__jbIdx = idx;
  return out;
}
"""

YES = "Yes"
NO = "No"


def _ctx(profile, job):
    d = dict(profile)
    d["full_name"] = f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip()
    d["job_title"] = (job or {}).get("title", "the advertised")
    d["company"] = (job or {}).get("company", "your company")
    return d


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
    (r"phone|mobile|contact number|telephone", "phone"),
    (r"post\s*code|postal|zip", "postcode"),
    (r"where are you (located|based)|are you based (near|in)|where do you (currently )?live",
     lambda c: f"I'm based in {c.get('city')}" if c.get("city") else None),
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
    (r"right to work|work rights|legally (authori[sz]ed|entitled|able)|authori[sz]ed to work|eligib|"
     r"citizen|permanent resident|visa", "work_rights"),
    (r"driver'?s? licen[cs]e|driving licen[cs]e|own (a )?(car|vehicle)", "drivers_licence"),
    (r"relocat", "willing_to_relocate"),
    (r"police check|background check|criminal (history|record) check|willing to undergo", lambda c: YES),
    (r"years|how (many|much) experience|experience do you have", "years_experience"),
    (r"commute|travel to|comfortable (working|commuting)", lambda c: YES),
    (r"hear about|how did you find", lambda c: "Seek" if c.get("_portal") == "seek" else "LinkedIn"),
]


_DIAL = {"australia": "61", "new zealand": "64", "united kingdom": "44", "united states": "1", "canada": "1",
         "ireland": "353", "india": "91", "philippines": "63", "singapore": "65", "south africa": "27"}


def dial_code(country):
    """'New Zealand' -> 'New Zealand (+64)' (matches drop-downs like Workday's; plain boxes get just '+64')."""
    c = (country or "").strip()
    code = _DIAL.get(c.lower())
    return f"{c} (+{code})" if code else None


def answer_for(label, profile, job=None):
    """Return the answer string for a question label, or None if we don't know."""
    ctx = _ctx(profile, job)
    low = (label or "").lower()
    for item in profile.get("custom_answers") or []:
        m = (item.get("match") or "").strip().lower()
        if m and m in low:
            return _fmt(item.get("answer", ""), ctx)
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
    texts = [(o, t) for o, t in texts if t and not re.match(r"^(select|choose|please)", t)]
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
            nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", t)]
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
    texts = [t for t in dict.fromkeys(t.strip() for t in texts) if t and not re.match(r"^(select|choose|please)", t, re.I)]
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
                return best["text"]
        except Exception:
            pass
    try:
        page.keyboard.press("Escape")
    except Exception:
        pass
    return None


def fill_fields(page, profile, job=None, root_selector=None, log=print, strict=False):
    """Fill everything we can. Returns list of unanswered question labels (required ones).
    strict=True treats every question as required - for forms (like SEEK's) that insist on answers
    without marking the questions as required."""
    root = page.locator(root_selector).first if root_selector else None
    handle = root.element_handle() if root is not None and root.count() else None
    fields = page.evaluate(_COLLECT_JS, handle)
    if strict:
        for f in fields:
            if f["kind"] in ("text", "textarea", "select", "radio"):
                f["required"] = True
    unanswered = []
    scope = page

    def el(idx):
        return scope.locator(f'[data-jb-idx="{idx}"]').first

    uploaded = set()
    for f in fields:
        label = f.get("label", "")
        short = label.split(" | ")[0][:120]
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

            if f["kind"] == "select":
                if f.get("value"):
                    continue
                ans = answer_for(label, profile, job)
                opt = pick_option(f["options"], ans) if ans else None
                if opt:
                    el(f["idx"]).select_option(value=opt["value"])
                    log(f"  {short} -> {opt['text']}")
                elif f.get("required"):
                    _remember_options(short, [o["text"] for o in f["options"]])
                    unanswered.append(short)
                continue

            # text / textarea
            if (f.get("value") or "").strip():
                continue
            ans = answer_for(label, profile, job)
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
    return unanswered

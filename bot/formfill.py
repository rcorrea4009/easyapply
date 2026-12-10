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
  const labelOf = el => {
    let parts = [];
    if (el.labels && el.labels.length) parts.push(txt(el.labels[0]));
    if (el.getAttribute('aria-label')) parts.push(el.getAttribute('aria-label'));
    const lb = el.getAttribute('aria-labelledby');
    if (lb) lb.split(/\s+/).forEach(id => { const n = document.getElementById(id); if (n) parts.push(txt(n)); });
    if (el.placeholder) parts.push(el.placeholder);
    if (!parts.join('').trim()) {
      // walk up looking for nearby question text
      let p = el.parentElement;
      for (let i = 0; i < 4 && p; i++, p = p.parentElement) {
        const t = txt(p);
        if (t && t.length < 300) { parts.push(t); break; }
      }
    }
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
                type, idx: el.dataset.jbIdx, label: labelOf(el), value: el.value || '', checked: !!el.checked, required };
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
    (r"country code", None),
    (r"phone|mobile|contact number|telephone", "phone"),
    (r"post\s*code|postal|zip", "postcode"),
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
    if a in ("yes", "y", "true"):
        for o, t in texts:
            if re.match(r"^(yes|i am|i do|i have|i can|i'm|true)\b", t):
                return o
    if a in ("no", "n", "false"):
        for o, t in texts:
            if re.match(r"^(no|i am not|i don't|i do not|i won't|false)\b", t):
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


def fill_fields(page, profile, job=None, root_selector=None, log=print):
    """Fill everything we can. Returns list of unanswered question labels (required ones)."""
    root = page.locator(root_selector).first if root_selector else None
    handle = root.element_handle() if root is not None and root.count() else None
    fields = page.evaluate(_COLLECT_JS, handle)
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
                    el(opt["idx"]).check(force=True)
                    log(f"  {short} -> {opt['text']}")
                else:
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
                el(f["idx"]).fill(ans)
                log(f"  {short} -> {ans[:40]}{'…' if len(ans) > 40 else ''}")
            elif f.get("required"):
                unanswered.append(short)
        except Exception as e:  # keep going on any single-field error
            log(f"  could not fill '{short}': {e.__class__.__name__}")
            if f.get("required"):
                unanswered.append(short)
    return unanswered

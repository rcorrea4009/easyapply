"""Helpers shared by the Seek and LinkedIn modules."""
import os
import re
import time


def visible(locator):
    try:
        return locator.count() > 0 and locator.first.is_visible()
    except Exception:
        return False


def click_text(scope, pattern, roles=("button", "link")):
    """Click the first visible button/link whose accessible name matches regex `pattern`."""
    rx = re.compile(pattern, re.I)
    for role in roles:
        loc = scope.get_by_role(role, name=rx)
        for i in range(min(loc.count(), 6)):
            item = loc.nth(i)
            try:
                if item.is_visible() and item.is_enabled():
                    item.click()
                    return True
            except Exception:
                pass
    return False


def has_text_control(scope, pattern, roles=("button", "link")):
    rx = re.compile(pattern, re.I)
    for role in roles:
        loc = scope.get_by_role(role, name=rx)
        for i in range(min(loc.count(), 6)):
            try:
                if loc.nth(i).is_visible():
                    return True
            except Exception:
                pass
    return False


def close_error_popups(page, log=print):
    """Close pop-ups such as SEEK's "Unable to upload photo" that block the Continue button."""
    try:
        dlg = page.locator("[role=dialog]:visible, [aria-modal=true]:visible")
        for i in range(min(dlg.count(), 3)):
            d = dlg.nth(i)
            t = (d.inner_text() or "").lower()
            if re.search(r"unable to|error|went wrong|couldn.t|profile photo", t):
                log("  closing pop-up: " + t.strip().splitlines()[0][:60])
                if not click_text(d, r"^(close|dismiss|cancel|ok|got it)$", roles=("button",)):
                    page.keyboard.press("Escape")
                page.wait_for_timeout(600)
    except Exception:
        pass


_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun",
                                        "jul", "aug", "sep", "oct", "nov", "dec"), 1)}


def applied_date(page):
    """If the job page says you've already applied ("You applied on 29 Nov 2026", "Applied 3 days ago"),
    return that date as YYYY-MM-DD, otherwise None."""
    from datetime import date, datetime, timedelta
    try:
        text = page.locator("body").inner_text()[:30000]
    except Exception:
        return None
    m = re.search(r"\bapplied on (\d{1,2})(?:st|nd|rd|th)? ([a-z]{3,9})\.?,? (\d{4})", text, re.I)
    if m:
        day, mon, year = m.group(1), m.group(2), m.group(3)
    else:
        m = re.search(r"\bapplied on ([a-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})", text, re.I)
        if m:
            mon, day, year = m.group(1), m.group(2), m.group(3)
    if m and mon[:3].lower() in _MONTHS:
        try:
            return date(int(year), _MONTHS[mon[:3].lower()], int(day)).isoformat()
        except ValueError:
            pass
    m = re.search(r"\b(?:you )?applied (today|yesterday)\b", text, re.I)
    if m:
        return (date.today() - timedelta(days=m.group(1).lower() == "yesterday")).isoformat()
    m = re.search(r"\b(?:you )?applied (\d+|an?|one) (second|minute|hour|day|week|month)s? ago", text, re.I)
    if m:
        n = 1 if not m.group(1).isdigit() else int(m.group(1))
        per = {"second": 0, "minute": 0, "hour": 0, "day": 1, "week": 7, "month": 30}[m.group(2).lower()]
        if m.group(2).lower() == "hour":
            return (datetime.now() - timedelta(hours=n)).date().isoformat()
        return (date.today() - timedelta(days=n * per)).isoformat()
    return None


def wait_for_human(page, is_done, log, what, timeout=300):
    """Pause while you solve a captcha / 2-step code / manual login in the browser window."""
    log(f"⏸  {what} — please finish it in the browser window (waiting up to {timeout // 60} min)…")
    end = time.time() + timeout
    while time.time() < end:
        try:
            if is_done():
                log("▶  Continuing.")
                return True
        except Exception:
            pass
        page.wait_for_timeout(2000)
    log("✖  Timed out waiting.")
    return False


_FORM_SEL = ("input[type=file], input[autocomplete=given-name], input[name*=first i], "
             "input[id*=first i], input[name*=fname i]")
# Words/links that mention "apply" but aren't the company's own Apply button.
_APPLY_SKIP = (r"with (seek|linkedin|indeed)|how to apply|applied|apply filter|job alert|by e-?mail|via e-?mail|"
               r"save (this )?job|share|refer a friend|(all|other|more|similar) (jobs|roles|openings|positions)|"
               r"^(back|home|careers|jobs|search)$")
_SKIP_HOSTS = r"//([^/]*\.)?(seek|linkedin|indeed|facebook|twitter|x)\.(com|co)(\.[a-z]{2})?(:\d+)?/"
# Applicant-tracking systems companies send you to for the actual form.
_ATS = (r"lever\.co|greenhouse\.io|myworkdayjobs|workday|smartrecruiters|bamboohr\.com|workable\.com|pageuppeople|"
        r"jobadder|ashbyhq|teamtailor|recruitee|jobvite|icims|successfactors|taleo|livehire|applynow\.net\.au|"
        r"elmotalent|employmenthero|breezy\.hr|personio|jazzhr|applytojob|rippling|dayforce|scouttalent|"
        r"martianlogic|expr3ss|apply\.")

# Runs inside the page: reads every clickable thing and scores how likely it is to be the Apply button.
_SCAN_JS = r"""([skipSrc, hostSrc, atsSrc]) => {
  const skip = new RegExp(skipSrc, 'i'), badHost = new RegExp(hostSrc, 'i'), ats = new RegExp(atsSrc, 'i');
  const exact = /^(apply( now| online| here| today| for (this|the) (job|role|position))?|start (your |my )?application|begin (your )?application|i'?m interested|submit (an |your )?application)$/i;
  const out = [];
  let n = 0;
  const els = document.querySelectorAll('a, button, [role=button], [role=link], input[type=submit], input[type=button], ' +
                                        '[onclick], [class*=apply i], [id*=apply i], [data-automation*=apply i]');
  for (const el of els) {
    const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
    if (r.width < 4 || r.height < 4 || cs.visibility === 'hidden' || cs.display === 'none') continue;
    const text = (el.innerText || el.value || '').replace(/\s+/g, ' ').trim();
    const label = [text, el.getAttribute('aria-label') || '', el.getAttribute('title') || ''].join(' ').trim();
    let href = el.closest('a') ? el.closest('a').href : '';
    if (/^(javascript|mailto|tel):/i.test(href) || href.endsWith('#')) href = '';
    if (skip.test(label) || (href && badHost.test(href))) continue;
    let score = 0;
    if (exact.test(text)) score = 100;
    else if (/\bapply\b/i.test(label) && text.length <= 40) score = 80;
    else if (/\b(apply|application)\b/i.test(label) && text.length <= 60) score = 50;
    if (href) {
      if (/\/apply\b|applynow|apply-now|\/application\b|jobapply|\/applications\/new/i.test(href)) score += 30;
      if (ats.test(href) && text.length <= 40) score += 20;
    }
    if (!score) continue;
    const id = 'jb' + (n++);
    el.setAttribute('data-jb-apply', id);
    out.push({id, text: text.slice(0, 60), href, score});
  }
  return out;
}"""


def _looks_like_form(page):
    """True when the application form itself is already showing (not just the job description)."""
    return page.locator(_FORM_SEL).count() > 0


def _form_in_frame(page):
    """If the form sits in an embedded frame (common with job-application systems), return that frame's URL."""
    for fr in page.frames[1:]:
        try:
            if fr.url.startswith("http") and fr.locator(_FORM_SEL).count():
                return fr.url
        except Exception:
            pass
    return None


def find_apply_targets(page):
    """Read the page (and any embedded frames) and return Apply candidates, best first."""
    found = []
    for fr in page.frames:
        try:
            for c in fr.evaluate(_SCAN_JS, [_APPLY_SKIP, _SKIP_HOSTS, _ATS]):
                found.append((c, fr))
        except Exception:
            pass
    found.sort(key=lambda x: (-x[0]["score"], len(x[0]["text"])))
    return found


def dismiss_cookie_banner(page, log=print):
    """Close a cookie banner so it can't cover buttons. Picks the least-tracking choice offered."""
    for rx in (r"^(reject( all)?|decline( all)?|(accept )?(only )?(necessary|essential)( cookies)?( only)?)$",
               r"^(accept( all)?( cookies)?|allow( all)?( cookies)?|i agree|agree|got it|ok)$"):
        for root in (page.locator("[id*=cookie i], [class*=cookie i], [id*=consent i], [class*=consent i], "
                                  "[aria-label*=cookie i], [role=dialog]"),):
            for i in range(min(root.count(), 5)):
                try:
                    if root.nth(i).is_visible() and click_text(root.nth(i), rx, roles=("button", "link")):
                        log("  closed the cookie banner")
                        page.wait_for_timeout(800)
                        return True
                except Exception:
                    pass
    return False


def click_apply_button(page, log=print):
    """On a company job page that shows the description first, click its own Apply button.
    Returns the page the application form opened on (same tab or a new one)."""
    def settle(p):
        try:
            p.wait_for_load_state("domcontentloaded", timeout=30000)
        except Exception:
            pass
        p.wait_for_timeout(2000)

    for hop in range(3):  # e.g. company job page -> its job-application system -> the form
        if _looks_like_form(page):
            return page
        frame_url = _form_in_frame(page)
        if frame_url:
            log("  the form is in an embedded frame — opening it directly")
            page.goto(frame_url, wait_until="domcontentloaded")
            settle(page)
            return page
        dismiss_cookie_banner(page, log)
        targets = find_apply_targets(page)
        if not targets:
            if hop == 0:
                log("  read the page but found no Apply button or apply link")
            return page
        c, fr = targets[0]
        log(f"  found Apply on the page: “{c['text'] or c['href'][:70]}” — opening it")
        before_pages, before_url = len(page.context.pages), page.url
        snap = page.locator("body").inner_text()[:4000]
        try:
            fr.locator(f'[data-jb-apply="{c["id"]}"]').first.click(timeout=8000)
            page.wait_for_timeout(3500)
        except Exception:
            pass
        if len(page.context.pages) > before_pages:
            page = page.context.pages[-1]
            settle(page)
        elif page.url == before_url and not _looks_like_form(page):
            if c["href"].startswith("http") and c["href"].split("#")[0] != before_url.split("#")[0]:
                page.goto(c["href"], wait_until="domcontentloaded")  # the click did nothing; follow the link
                settle(page)
            elif page.locator("body").inner_text()[:4000] == snap:
                return page  # nothing changed; don't keep clicking the same thing
    return page


def open_external(page, context, click_fn, log):
    """Click the job board's Apply button and return the company's page (new tab or same tab)."""
    before = len(context.pages)
    try:
        with context.expect_page(timeout=10000) as pinfo:
            click_fn()
        ext = pinfo.value
    except Exception:
        ext = context.pages[-1] if len(context.pages) > before else page
    try:
        ext.wait_for_load_state("domcontentloaded", timeout=30000)
    except Exception:
        pass
    return ext


_CONSENT = re.compile(r"privacy|terms|consent|acknowledg|i agree|i accept|i confirm|i declare|declaration|"
                      r"information (i have )?(provided|supplied) is (true|accurate|correct)", re.I)
_MARKETING = re.compile(r"marketing|newsletter|job alerts?|promotion|offers|sms me|subscribe|talent (pool|community)", re.I)


def tick_required_consents(page, log):
    """Tick required privacy / declaration boxes (never marketing or job-alert boxes)."""
    try:
        boxes = page.locator("input[type=checkbox]:not(:checked)")
        for i in range(min(boxes.count(), 15)):
            b = boxes.nth(i)
            lab = b.evaluate("""el => { const l = (el.labels && el.labels[0]) ? el.labels[0].innerText : '';
                                       return (l + ' ' + (el.getAttribute('aria-label') || '') + ' ' +
                                       (el.parentElement ? el.parentElement.innerText : '')).slice(0, 300); }""")
            req = b.evaluate("el => el.required || el.getAttribute('aria-required') === 'true'")
            if _CONSENT.search(lab) and not _MARKETING.search(lab) and (req or re.search(r"\*", lab)):
                b.check(force=True)
                log("  ticked: " + re.sub(r"\s+", " ", lab).strip()[:70])
    except Exception:
        pass


SUBMIT_RX = r"^(submit( (my |your )?application)?|send( (my |your )?application)?|complete( (my |your )?application)?|apply|apply now|finish|submit and apply)$"
NEXT_RX = r"^(next|continue|save (and|&) continue|save (and|&) next|proceed|next step|continue to next step)$"
_DONE = re.compile(r"thank you for (your )?appl|application (has been |was )?(received|submitted|sent)|"
                   r"we(\'| ha)ve received your application|successfully (submitted|applied)", re.I)


def _account_wall(page):
    if not page.locator("input[type=password]:visible").count():
        return False
    other = page.locator("input:visible:not([type=password]):not([type=hidden]):not([type=checkbox]), textarea:visible").count()
    text = page.locator("body").inner_text()[:20000]
    return other <= 3 or bool(re.search(r"create (an |your )?account|sign in to apply|log ?in to apply|register to apply", text, re.I))


def submit_external(page, log):
    if not click_text(page, SUBMIT_RX, roles=("button", "link")):
        return False
    page.wait_for_timeout(5000)
    ok = bool(_DONE.search(page.locator("body").inner_text()[:20000]))
    log("  company site: application submitted ✓" if ok else
        "  company site: pressed Submit (couldn't see a confirmation message — check your email)")
    return True


# ── company-site accounts ─────────────────────────────────────────────
_ACCOUNTS_FILE = None


def _accounts_path():
    from .store import DATA
    return DATA / "company_accounts.json"


def company_accounts():
    import json
    p = _accounts_path()
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _remember_account(host, status, job):
    import json, time
    acc = company_accounts()
    acc[host] = {"status": status, "company": job.get("company", ""), "when": time.strftime("%Y-%m-%d %H:%M")}
    _accounts_path().write_text(json.dumps(acc, indent=2), encoding="utf-8")


def _site_login():
    """Login for company careers sites: COMPANY_SITES_* if set, otherwise your SEEK login."""
    email = os.getenv("COMPANY_SITES_EMAIL", "").strip() or os.getenv("SEEK_EMAIL", "").strip()
    pw = os.getenv("COMPANY_SITES_PASSWORD", "").strip() or os.getenv("SEEK_PASSWORD", "").strip()
    return email, pw


def _fill_email(page, email):
    loc = page.locator("input[type=email]:visible, input[autocomplete=username]:visible, "
                       "input[name*=email i]:visible, input[id*=email i]:visible, "
                       "input[name*=user i]:visible, input[id*=user i]:visible")
    if loc.count():
        loc.first.fill(email)
        return True
    return False


def _fill_passwords(page, pw):
    pw_boxes = page.locator("input[type=password]:visible")
    for i in range(pw_boxes.count()):
        pw_boxes.nth(i).fill(pw)
    return pw_boxes.count()


def _has_captcha(page):
    return page.locator("iframe[src*=recaptcha], iframe[src*=hcaptcha], iframe[src*=turnstile], "
                        ".g-recaptcha, .h-captcha").count() > 0


_VERIFY = re.compile(r"verify your (email|account)|verification (code|email|link)|confirm your email|"
                     r"check your (email|inbox)|activate your account|activation (link|email)|we(\'ve| have) sent", re.I)


def handle_account(page, profile, job, log):
    """Sign in to, or create, an account on a company careers site.
    Returns ("ok" | "verify" | "fail", message)."""
    from urllib.parse import urlparse
    from .formfill import fill_fields
    email, pw = _site_login()
    host = urlparse(page.url).hostname or "company site"
    if not email or not pw:
        return "fail", "This company's site needs an account — add your SEEK email and password to .env first."
    if _has_captcha(page):
        return "fail", "This company's site has an “I'm not a robot” check — use “Finish it myself”."

    if page.locator("input[type=password]:visible").count() < 2:
        # 1) try signing in — you may already have an account from an earlier application
        log(f"  company site wants an account — trying to sign in to {host}")
        _fill_email(page, email)
        if not page.locator("input[type=password]:visible").count():
            click_text(page, r"^(next|continue)$", roles=("button",))
            page.wait_for_timeout(2500)
        if _fill_passwords(page, pw):
            click_text(page, r"^(sign ?in|log ?in|login|continue|next|submit)$", roles=("button",))
            page.wait_for_timeout(4000)
            if not _account_wall(page):
                _remember_account(host, "signed in", job)
                log("  signed in ✓")
                return "ok", ""
        # 2) no account yet — find the "create account" link
        log("  no account there yet — creating one with your SEEK email and password")
        if not click_text(page, r"create (an |your )?account|register|sign ?up|new (user|candidate)|"
                                r"don.?t have an account|join now|get started", roles=("link", "button")):
            return "fail", "This company's site needs an account and I couldn't find how to create one — use “Finish it myself”."
        page.wait_for_timeout(3000)
        if _has_captcha(page):
            return "fail", "Creating an account here needs an “I'm not a robot” check — use “Finish it myself”."

    # 3) fill the registration form
    _fill_email(page, email)
    _fill_passwords(page, pw)
    fill_fields(page, dict(profile, email=email), job, log=lambda *a: None)
    tick_required_consents(page, log)
    if not click_text(page, r"^(create( my| an)? account|register|sign ?up|create|submit|continue|next|join)$",
                      roles=("button",)):
        return "fail", "Couldn't find the button to create the account — use “Finish it myself”."
    page.wait_for_timeout(5000)
    body = page.locator("body").inner_text()[:20000]
    if _VERIFY.search(body):
        _remember_account(host, "created — verify email", job)
        log(f"  account created on {host} — it wants you to confirm your email")
        return "verify", (f"Account created on {host} — open the email they sent to {email}, "
                          "confirm it, then click Try again.")
    if _account_wall(page) or page.locator("input[type=password]:visible").count():
        err = page.locator("[role=alert]:visible, .error:visible, [class*=error]:visible").all_inner_texts()
        msg = (" ".join(err)[:160] or "the site didn't accept it").strip()
        _remember_account(host, "couldn't create", job)
        return "fail", f"Couldn't create an account on {host} ({msg}) — use “Finish it myself”."
    _remember_account(host, "created", job)
    log(f"  account created on {host} ✓")
    return "ok", ""


def apply_external(page, profile, job, auto_submit, log):
    """Fill in an application on the company's own website, page by page.
    Returns (status, unanswered, page)."""
    from .formfill import fill_fields
    page.wait_for_timeout(2500)
    log(f"  company site: {page.url[:90]}")
    # Many career pages show the job first with their own "Apply" button.
    page = click_apply_button(page, log)
    profile = dict(profile, _portal=profile.get("_portal"))
    unanswered = []
    tried_account = False
    for step in range(10):
        if _account_wall(page):
            if tried_account:
                return "needs_input", ["Still asked to sign in after creating the account — use “Finish it myself”."], page
            tried_account = True
            result, msg = handle_account(page, profile, job, log)
            if result != "ok":
                return "needs_input", [msg], page
            page.wait_for_timeout(2000)
            if not _looks_like_form(page) and click_text(page, r"^continue( (your|my) application)?$"):
                page.wait_for_timeout(3000)
            page = click_apply_button(page, log)
            continue
        unanswered = fill_fields(page, profile, job, log=log)
        tick_required_consents(page, log)
        close_error_popups(page, log)
        if has_text_control(page, SUBMIT_RX, roles=("button",)) and not has_text_control(page, NEXT_RX, roles=("button",)):
            if unanswered:
                return "needs_input", unanswered, page
            if auto_submit:
                submit_external(page, log)
                return "applied", [], page
            log("  company site: everything filled — ready for you to check and submit.")
            return "ready_for_review", [], page
        before = page.url
        snap = page.locator("body").inner_text()[:3000]
        if not click_text(page, NEXT_RX, roles=("button", "link")):
            if unanswered:
                return "needs_input", unanswered, page
            return "needs_input", ["Couldn't work out how to continue on this company's site — "
                                   "use “Finish it myself”."], page
        page.wait_for_timeout(3500)
        if page.url == before and page.locator("body").inner_text()[:3000] == snap:
            return "needs_input", unanswered or ["The company's site didn't accept the page — "
                                                 "use “Finish it myself”."], page
    return "needs_input", unanswered or ["Too many pages"], page


def fill_external(page, profile, job, log):
    """Best-effort fill of a company's own careers site. Never submits by itself."""
    from .formfill import fill_fields
    try:
        page.wait_for_load_state("domcontentloaded", timeout=30000)
    except Exception:
        pass
    page.wait_for_timeout(2500)
    log(f"  external site: {page.url[:90]}")
    # Many career pages show the description first with another "Apply" button.
    page = click_apply_button(page, log)
    unanswered = fill_fields(page, profile, job, log=log)
    if re.search(r"sign ?in|log ?in|create (an )?account|register", page.content()[:200000], re.I) and \
            page.locator("input[type=password]:visible").count():
        unanswered.insert(0, "This site wants you to sign in / create an account")
    return unanswered

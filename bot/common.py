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
                    try:
                        item.click(timeout=8000)
                    except Exception:
                        # something is lying over it (e.g. TikTok's chat-assistant layer): click the element itself
                        item.evaluate("e => e.click()")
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


_CHECK_RX = (r"just a moment|check(ing)? your (connection|browser)|verify(ing)? (that )?you are (a )?human|"
             r"are you a robot|security check|press (&|and) hold")


def connection_check(page):
    """True while the site shows a "Just a moment… checking your connection" page instead of its content."""
    try:
        text = page.title() + " " + page.locator("body").inner_text(timeout=3000)[:800]
    except Exception:
        return False
    return bool(re.search(_CHECK_RX, text, re.I))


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
               r"^(back|home|careers|jobs|search)$|search (and|&) apply|search (for )?(jobs|roles)|"
               r"what (information|do i need)|how (do i|to) apply|information (do )?i need|faq|help|"
               r"course|study|enrol|student|powered by|preview|sample|example|"
               r"^(sap )?(successfactors|workday|greenhouse|lever|pageup|taleo|icims|smartrecruiters|jobvite|dayforce)$")
_SKIP_HOSTS = (r"//([^/]*\.)?(seek|linkedin|indeed|facebook|twitter|x)\.(com|co)(\.[a-z]{2})?(:\d+)?/|"
               # the software vendors' own websites ("Powered by SAP SuccessFactors" logos), not company job sites
               r"//([^/]*\.)?sap\.com(/|$)|//(www\.)?(successfactors|workday|greenhouse|dayforce)\.com(/|$)")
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
    // links back to this same page (e.g. "Skip to main content") are never the way in
    if (href && href.split('#')[0] === location.href.split('#')[0]) href = '';
    if (/^skip to\b/i.test(text)) continue;
    if (skip.test(label) || (href && badHost.test(href))) continue;
    let score = 0;
    if (exact.test(text)) score = 100;
    else if (/\bapply\b/i.test(label) && text.length <= 40) score = 80;
    // "application" alone is often part of a job title ("Application Engineer"), so only count it in phrases
    else if (/\b(start|begin|submit|continue|complete|send)( (my|your|an))? application\b|\bapplication form\b/i.test(label)
             && text.length <= 60) score = 50;
    if (href) {
      if (/\/apply\b|applynow|apply-now|\/application\b|jobapply|\/applications\/new/i.test(href)) score += 30;
      // a link to a job-application system counts, but not one back into the system we're already on (logo, home)
      let host = '';
      try { host = new URL(href).host; } catch (e) {}
      if (ats.test(href) && text.length <= 40 && host !== location.host) score += 20;
    }
    if (!score) continue;
    if (el.closest('[role=dialog], [aria-modal=true]')) score += 15;  // e.g. Workday's "Apply Manually" pop-up
    const id = 'jb' + (n++);
    el.setAttribute('data-jb-apply', id);
    out.push({id, text: text.slice(0, 60), href, score});
  }
  return out;
}"""


def _looks_like_form(page):
    """True when the application form itself is showing (not just the job description).
    Hidden forms (newsletter / contact pop-ups) don't count."""
    if page.locator("input[autocomplete=given-name]:visible, input[name*=first i]:visible, "
                    "input[id*=first i]:visible, input[name*=fname i]:visible, input[name*=given i]:visible, "
                    "input[id*=given i]:visible, [data-automation-id=applyFlowPage] input:visible").count():
        return True  # (Workday's apply pages, e.g. "My Information", count too)
    if page.get_by_label(re.compile(r"^(first|given) name", re.I)).count():
        return True
    # upload boxes are often hidden behind a styled button, so count them only next to other visible boxes
    return page.locator("input[type=file]").count() > 0 and \
        page.locator("input[type=text]:visible, input[type=email]:visible, input[type=tel]:visible, textarea:visible").count() >= 2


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

    clicked = set()
    for hop in range(4):  # e.g. company job page -> its job-application system -> "Apply manually" -> the form
        # Sites like Workday and Greenhouse build the page with scripts after it loads,
        # so keep reading it for a while instead of giving up on the first look.
        targets, frame_url, end = [], None, time.time() + 20
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        while True:
            if _looks_like_form(page) or _account_wall(page) or _signin_chooser(page):
                return page  # the form, or a sign-in step the caller handles
            frame_url = _form_in_frame(page)
            if frame_url:
                break
            dismiss_cookie_banner(page, log)
            targets = [t for t in find_apply_targets(page) if (t[0]["text"], t[0]["href"]) not in clicked]
            # A real "Apply" button (score 50+) wins at once; weak guesses only if nothing better shows up in time.
            if (targets and targets[0][0]["score"] >= 50) or time.time() > end:
                break
            page.wait_for_timeout(1500)
        if frame_url:
            log("  the form is in an embedded frame — opening it directly")
            page.goto(frame_url, wait_until="domcontentloaded")
            settle(page)
            return page
        if not targets:
            if hop == 0:
                log("  read the page for 20 seconds but found no Apply button or apply link")
            return page
        c, fr = targets[0]
        clicked.add((c["text"], c["href"]))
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


_EMAIL_OPTION = r"^((sign|log) ?in|continue|apply|sign up|register) (with|using|by|via) (your )?e-?mail( address)?$|^use (your |my )?e-?mail$"
_GOOGLE_OPTION = r"^\W*((sign|log) ?in|continue|sign up) with google$"  # (\W*: icon-font characters first)
# any Google button, incl. ones next to a sign-up form (FDM: "Login with Google" / "Register with Google")
_GOOGLE_ANY = r"^\W*((sign|log) ?in|login|continue|sign up|register|apply) (with|using|via) google$"
_GOOGLE_LOGIN = r"^\W*((sign|log) ?in|login|continue) with google$"  # preferred: works for an existing account too


def _signin_chooser(page):
    """A page that offers "Sign in with Apple / Google / LinkedIn / email" buttons before any password box (e.g. Workday)."""
    if page.locator("input[type=password]:visible").count():
        return False
    return has_text_control(page, _EMAIL_OPTION) or has_text_control(page, _GOOGLE_OPTION)


def google_signed_in(context):
    """True when the bot's browser is signed in to a Google account (you did it once with "Sign in to Google")."""
    try:
        return any(c["name"] in ("SID", "__Secure-1PSID") for c in context.cookies("https://accounts.google.com"))
    except Exception:
        return False


GOOGLE_PASSWORD = ("Google asked for your Google password before letting this site in — the bot will show you its "
                   "Chrome window next time so you can type it (it never types it), or use “Finish it myself”.")
WINDOW = None  # set by the worker: None = hidden browser, "minimized" or "visible" = a real Chrome window


def show_window(page, state="normal"):
    """Restore (or minimize again) the bot's Chrome window, e.g. so you can type a password yourself."""
    try:
        cdp = page.context.new_cdp_session(page)
        wid = cdp.send("Browser.getWindowForTarget")["windowId"]
        cdp.send("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": state}})
        if state == "normal":
            page.bring_to_front()
    except Exception:
        pass


GOOGLE_NEEDED = ("This site uses “Sign in with Google” — sign in to Google in the window the bot opens "
                 "(or press “Sign in to Google” in Settings), then click Try again.")


def handle_signin_chooser(page, log):
    """Pick a sign-in option: "Sign in with Google" when the bot's browser is signed in to your Google account
    (no new passwords or confirmation emails), otherwise "Sign in with email" with your company-site login.
    Returns (ok, message, page)."""
    if has_text_control(page, _GOOGLE_OPTION):
        # always Google when it's offered — one account to remember (you asked for this)
        if not google_signed_in(page.context):
            return False, GOOGLE_NEEDED, page
        ok, msg, page = _google_signin(page, log)
        if ok or msg == GOOGLE_PASSWORD:
            return ok, msg, page
        log("  Google sign-in didn't finish — using email instead")
    if click_text(page, _EMAIL_OPTION):
        log("  sign-in page: chose “Sign in with email”")
        page.wait_for_timeout(3000)
        return True, "", page
    if has_text_control(page, _GOOGLE_OPTION):
        return _google_signin(page, log)
    if _looks_like_form(page):
        return True, "", page  # a sign-up form on the same page (FDM): fill that instead
    return False, "This site's sign-in page has no email option — use “Finish it myself”.", page


def _google_signin(page, log):
    """Use "Sign in with Google" with the Google account the bot's browser is already signed in to.
    Never types your Google password. Returns (ok, message, page)."""
    email, _ = _site_login()
    log("  sign-in page: chose “Sign in with Google”")
    start_url = page.url
    try:
        with page.context.expect_page(timeout=8000) as pinfo:
            click_text(page, _GOOGLE_LOGIN) or click_text(page, _GOOGLE_ANY)
        g = pinfo.value  # Google opened a pop-up
    except Exception:
        g = page  # Google opened in the same tab
    try:
        # some sites go through their own redirect page first (FDM: /Popups/SingleSignOn.aspx)
        try:
            g.wait_for_url(re.compile(r"accounts\.google\."), timeout=15000)
        except Exception:
            pass
        g.wait_for_load_state("domcontentloaded", timeout=20000)
        g.wait_for_timeout(2500)
        # pick your account in Google's list — only when Google already knows it (no password box)
        if email and "google." in g.url and not g.locator("input[type=password]:visible").count():
            acct = g.locator(f'[data-identifier="{email}" i]:visible, [data-email="{email}" i]:visible')
            if not acct.count():
                acct = g.get_by_text(re.compile(re.escape(email), re.I)).locator("visible=true")
            if acct.count():
                acct.first.click()
                log(f"  Google: picked {email}")
                # Google takes a while here: wait until it lets us through, wants your password, or asks to continue
                for _ in range(25):
                    page.wait_for_timeout(1000)  # (wait on the site's page: Google's pop-up may close itself)
                    try:
                        if g.is_closed() or "google." not in g.url or                                 g.locator("input[type=password]:visible").count() or                                 has_text_control(g, r"^(continue|allow|confirm)$", roles=("button",)):
                            break
                    except Exception:
                        pass
        # Google sometimes wants your password again for a new site: that's yours to type, never the bot's
        if not g.is_closed() and "google." in g.url and g.locator("input[type=password]:visible").count():
            if not WINDOW:
                if g is not page:
                    g.close()
                else:
                    page.goto(start_url, wait_until="domcontentloaded")
                return False, GOOGLE_PASSWORD, page
            show_window(g)
            wait_for_human(g, lambda: g.is_closed() or "google." not in g.url
                           or not g.locator("input[type=password]:visible").count(), log,
                           "Google wants your Google password — type it in the Chrome window that just came up",
                           timeout=240)
            if WINDOW == "minimized" and not page.is_closed():
                show_window(page, "minimized")
            page.wait_for_timeout(3000)
        # the first time on a site, Google asks to share your name and email with it
        if not g.is_closed() and "google." in g.url:
            click_text(g, r"^(continue|allow|confirm)$", roles=("button",))
            page.wait_for_timeout(4000)
        if g.is_closed() or "google." not in g.url:
            log(f"  signed in with Google ({email})")
            page.wait_for_timeout(3000)
            return True, "", page
        try:
            from .store import DATA
            g.screenshot(path=str(DATA / "last_google_signin.png"))  # to see what Google wanted
        except Exception:
            pass
        log("  Google didn't let the bot through (" + g.title()[:60] + ") — picture saved in data/last_google_signin.png")
        if g is not page:
            g.close()
        else:
            page.goto(start_url, wait_until="domcontentloaded")  # back to the site's own page
            page.wait_for_timeout(2500)
    except Exception:
        pass
    return False, ("This site wants a Google sign-in — press “Sign in to Google” in Settings once "
                   "(the bot never types your Google password), then click Try again."), page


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
    loc = page.locator("input[data-automation-id=email]:visible, input[type=email]:visible, "
                       "input[autocomplete=username]:visible, input[autocomplete=email]:visible, "
                       "input[name*=email i]:visible, input[id*=email i]:visible, "
                       "input[name*=user i]:visible, input[id*=user i]:visible, "
                       "input[placeholder*=email i]:visible, input[placeholder*=e-mail i]:visible")
    if not loc.count():
        # e.g. Workday: a plain text box whose label says "Email Address"
        loc = page.get_by_label(re.compile(r"e-?mail|user ?name", re.I)).locator("visible=true")
    if loc.count():
        loc.first.fill(email)
        return True
    return False


def _click_submit(page, automation_ids, pattern):
    """Click a site's submit button. Workday lays an invisible "click_filter" layer over its buttons,
    so if the real button won't take the click, click that layer instead."""
    for aid in automation_ids:
        btn = page.locator(f"[data-automation-id={aid}]:visible")
        if not btn.count():
            continue
        try:
            btn.first.click(timeout=4000)
            return True
        except Exception:
            pass
        try:
            btn.first.locator("xpath=..").locator("[data-automation-id=click_filter]").first.click(timeout=4000)
            return True
        except Exception:
            pass
        try:
            btn.first.click(force=True, timeout=4000)
            return True
        except Exception:
            pass
    return click_text(page, pattern, roles=("button",))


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


def _click_any_text(page, pattern):
    """Click a visible element with this text even when it isn't a proper link/button
    (Workday's "Create Account" is an <a> without an address, so it isn't seen as a link)."""
    loc = page.locator("[data-automation-id*=createAccount i], a, button, [role=button], span, div") \
              .filter(has_text=re.compile(pattern, re.I))
    for i in range(min(loc.count(), 30) - 1, -1, -1):  # innermost matches come last; try them first
        item = loc.nth(i)
        try:
            t = (item.inner_text() or "").strip()
            if item.is_visible() and len(t) < 60:
                try:
                    item.click(timeout=5000)
                except Exception:
                    item.evaluate("e => e.click()")  # covered by an overlay
                return True
        except Exception:
            pass
    return False


def handle_account(page, profile, job, log, sign_in_only=False):
    """Sign in to, or create, an account on a company careers site.
    sign_in_only: we just created the account, so only sign in with it.
    Returns ("ok" | "verify" | "fail", message)."""
    from urllib.parse import urlparse
    from .formfill import fill_fields
    email, pw = _site_login()
    host = urlparse(page.url).hostname or "company site"
    m = re.search(r"[?&]company=([^&]+)", page.url)
    if m and "successfactors" in host:
        host += "/" + m.group(1)  # one SuccessFactors site serves many companies, each with its own accounts
    if not email or not pw:
        return "fail", "This company's site needs an account — add your SEEK email and password to .env first."
    if _has_captcha(page):
        return "fail", "This company's site has an “I'm not a robot” check — use “Finish it myself”."

    shared = "successfactors" in host and "/" not in host  # can't tell which company's account this is
    known = not shared and (company_accounts().get(host) or {}).get("status", "").startswith(("created", "signed in"))
    if (sign_in_only or known) and page.locator("input[type=password]:visible").count() >= 2:
        # the account exists already, but we're looking at the sign-up form (Toyota opens on it): sign in instead
        _click_submit(page, ["signInLink"], r"^(sign ?in|log ?in)$")
        page.wait_for_timeout(3000)
        sign_in_only = True
    if page.locator("input[type=password]:visible").count() < 2:
        # 1) try signing in — you may already have an account from an earlier application
        log(f"  company site wants an account — trying to sign in to {host}")
        _fill_email(page, email)
        if not page.locator("input[type=password]:visible").count():
            click_text(page, r"^(next|continue)$", roles=("button",))
            page.wait_for_timeout(2500)
        if _fill_passwords(page, pw):
            _click_submit(page, ["signInSubmitButton"], r"^(sign ?in|log ?in|login|continue|next|submit)$")
            page.wait_for_timeout(4000)
            if not _account_wall(page):
                _remember_account(host, "signed in", job)
                log("  signed in ✓")
                return "ok", ""
        if sign_in_only:
            err = " ".join(page.locator("[role=alert]:visible, [data-automation-id*=error i]:visible").all_inner_texts())[:160]
            return "verify", (f"The account on {host} was created but signing in didn't work"
                              + (f" (the site says: {err.strip()})" if err.strip() else "")
                              + f" — it usually needs you to confirm the email they sent to {email}. "
                                "Confirm it, then click Try again.")
        # 2) no account yet — unless we made one here before (then it's waiting for you to confirm the email)
        if known:
            return "verify", (f"There's already an account on {host} (made by the bot), but signing in didn't work — "
                              f"open the email they sent to {email}, confirm it, then click Try again. "
                              "If there's no email, use “Forgot your password?” on their site.")
        log(f"  no account there yet — creating one with {email}")
        create_rx = (r"create (an |your )?account|register|sign ?up|new (user|candidate)|"
                     r"don.?t have an account|join now|get started")
        dismiss_cookie_banner(page, log=lambda *a: None)  # banners can sit on top of the link
        link = page.get_by_role("link", name=re.compile(create_rx, re.I)).locator("visible=true")
        href = link.first.get_attribute("href") if link.count() else None
        if not _click_submit(page, ["createAccountLink"], create_rx) and \
                not click_text(page, create_rx, roles=("link", "button")) and not _click_any_text(page, create_rx):
            return "fail", "This company's site needs an account and I couldn't find how to create one — use “Finish it myself”."
        # wait for the sign-up form (two password boxes) — some sites (SuccessFactors) take several seconds
        for i in range(15):
            page.wait_for_timeout(1000)
            if page.locator("input[type=password]:visible").count() >= 2:
                break
            if i == 5 and href and not href.startswith(("#", "javascript")):
                from urllib.parse import urljoin
                page.goto(urljoin(page.url, href), wait_until="domcontentloaded")  # the click didn't take: open the link
        page.wait_for_timeout(1000)
        if _has_captcha(page):
            return "fail", "Creating an account here needs an “I'm not a robot” check — use “Finish it myself”."

    if sign_in_only:
        return "fail", f"Couldn't get to the sign-in page on {host} — use “Finish it myself”."
    # 3) fill the registration form
    _fill_email(page, email)
    _fill_passwords(page, pw)
    fill_fields(page, dict(profile, email=email), job, log=lambda *a: None)
    tick_required_consents(page, log)
    # Workday's "I acknowledge the privacy policy" box must be ticked to create the account
    box = page.locator("input[data-automation-id=createAccountCheckbox]")
    if box.count() and not box.first.is_checked():
        try:
            box.first.check(force=True, timeout=4000)
        except Exception:
            box.first.evaluate("e => ((e.labels && e.labels[0]) || e).click()")
        log("  ticked the privacy-policy box needed to create the account")
    # chat / promo pop-ups that sit on top of the form (TikTok's assistant: "Try Now / Maybe Later")
    click_text(page, r"^(maybe later|not now|no,? thanks|dismiss)$", roles=("button",))
    # SuccessFactors: "Read and accept the data privacy statement" opens a pop-up with an Accept button
    if click_text(page, r"accept the (data )?privacy|privacy statement", roles=("link", "button")):
        page.wait_for_timeout(2500)
        if click_text(page, r"^(accept|i accept|agree|i agree)$", roles=("button",)):
            log("  accepted the privacy statement needed to create the account")
            page.wait_for_timeout(1500)
    err_sel = "[role=alert]:visible, .error:visible, [class*=error]:visible"
    hints = set(page.locator(err_sel).all_inner_texts())  # help text that's always shown isn't an error
    if not _click_submit(page, ["createAccountSubmitButton"],
                         r"^(create( my| an)? account|register|sign ?up|create|submit|continue|next|join)$"):
        return "fail", "Couldn't find the button to create the account — use “Finish it myself”."
    page.wait_for_timeout(5000)
    body = page.locator("body").inner_text()[:20000]
    if _VERIFY.search(body):
        _remember_account(host, "created — verify email", job)
        log(f"  account created on {host} — it wants you to confirm your email")
        return "verify", (f"Account created on {host} — open the email they sent to {email}, "
                          "confirm it, then click Try again.")
    if _account_wall(page) or page.locator("input[type=password]:visible").count():
        err = [t for t in page.locator(err_sel).all_inner_texts() if t.strip() and t not in hints]
        if not err:
            # no complaint, but no way forward either: usually it's waiting for a code it emailed you.
            # Remember the account so the next job at this company doesn't sign up (and email you) again.
            _remember_account(host, "created — verify email", job)
            return "verify", (f"{host} took the sign-up but didn't move on — it has probably emailed a code or link "
                              f"to {email}. Open that email, finish it with “Finish it myself”, then click Try again.")
        msg = " ".join(err)[:160].strip()
        _remember_account(host, "couldn't create", job)
        return "fail", f"Couldn't create an account on {host} ({msg}) — use “Finish it myself”."
    _remember_account(host, "created", job)
    log(f"  account created on {host} ✓")
    return "ok", ""


_BUTTONS_JS = r"""() => {
  const out = [];
  for (const e of document.querySelectorAll('button, input[type=submit], input[type=button], a, [role=button]')) {
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    if (!r.width || !r.height || s.visibility === 'hidden' || e.disabled) continue;
    const t = (e.innerText || e.value || e.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim();
    if (!t || t.length > 60) continue;
    if (e.tagName === 'A' && !/button|btn/i.test(e.className + ' ' + (e.getAttribute('role') || '')) &&
        (e.getAttribute('href') || '').match(/^https?:/) && !/apply|regist|continue|next|submit|start/i.test(t)) continue;
    e.setAttribute('data-jb-btn', out.length);
    out.push(t);
    if (out.length >= 60) break;
  }
  return out;
}"""


def _ask_claude_next(page, job, auto_submit, title_seen, log):
    """No obvious Next/Submit button: ask Claude which button moves the application on, and press it.
    Returns "clicked", "applied", "ready_for_review", or a message for you (None = nothing to say)."""
    from . import answerer, learner
    host = (re.match(r"https?://([^/:]+)", page.url or "") or [None, ""])[1].lower().removeprefix("www.")
    if not answerer.available() and not learner.playbook(host):
        return None
    buttons, text = [], ""
    for attempt in range(3):  # the page may still be loading / redirecting (e.g. SuccessFactors)
        try:
            page.wait_for_load_state("domcontentloaded", timeout=10000)
            buttons = page.evaluate(_BUTTONS_JS)
            text = page.locator("body").inner_text()[:6000]
            if buttons:
                break
        except Exception:
            pass
        page.wait_for_timeout(3000)
    if not buttons:
        return "This company's page had no buttons the bot could read — use “Finish it myself”."
    known = learner.playbook_choice(host, buttons)   # a button that worked on this site before
    if known:
        i, final = known
        reason = "worked on this site before"
        log(f"  playbook: click “{buttons[i][:50]}” (worked on {host} before)")
    else:
        if not answerer.available():
            return None
        i, final, reason = answerer.next_step(text, buttons, log)
    if i is not None:
        learner.CLICKS.append({"text": buttons[i], "final": bool(final)})
    if i is None:
        return (f"Claude looked at this page and couldn't see how to go on: {reason[:200]} — use “Finish it myself”."
                if reason else None)
    if final and not auto_submit:
        log("  company site: everything filled — ready for you to check and submit.")
        return "ready_for_review"
    if final and not title_seen:
        log(f"  company site: couldn't see “{job.get('title')}” on the form, so it might be a different job — "
            "not sending it; check it and submit yourself.")
        return "ready_for_review"
    try:
        page.locator(f"[data-jb-btn='{i}']").first.click(timeout=6000)
    except Exception:
        try:
            page.locator(f"[data-jb-btn='{i}']").first.click(force=True, timeout=4000)
        except Exception:
            return None
    if final:
        page.wait_for_timeout(5000)
        ok = bool(_DONE.search(page.locator("body").inner_text()[:20000]))
        log("  company site: application submitted ✓" if ok else
            "  company site: pressed Submit (couldn't see a confirmation message — check your email)")
        return "applied"
    return "clicked"


def shows_job_title(page, job):
    """True if the page shows (most of the words of) this job's title, so we know we're on the right job's form."""
    words = [w for w in re.findall(r"[a-z0-9]+", (job.get("title") or "").lower()) if len(w) > 2 or w.isdigit()]
    if not words:
        return True
    try:
        text = " ".join(re.findall(r"[a-z0-9]+", (page.title() + " " + page.locator("body").inner_text()[:20000]).lower()))
    except Exception:
        return False
    hits = sum(1 for w in words if re.search(rf"\b{re.escape(w)}\b", text))
    return hits >= max(1, round(len(words) * 0.75))


def apply_external(page, profile, job, auto_submit, log):
    """Fill in an application on the company's own website, page by page.
    Returns (status, unanswered, page)."""
    from .formfill import fill_fields
    page.wait_for_timeout(2500)
    log(f"  company site: {page.url[:90]}")
    # Many career pages show the job first with their own "Apply" button.
    page = click_apply_button(page, log)
    # the form may already be embedded in the page from an application system (e.g. Greenhouse on DroneShield's
    # site); the page's own boxes are then only newsletter/search ones, so open the embedded form directly
    inner = _form_in_frame(page)
    if inner and re.search(_ATS, inner) and not page.locator(
            "input[autocomplete=given-name]:visible, input[name*=first i]:visible, input[id*=first i]:visible").count():
        log(f"  the form is embedded from {inner[:70]} — opening it")
        page.goto(inner, wait_until="domcontentloaded")
        page.wait_for_timeout(3000)
    profile = dict(profile, _portal=profile.get("_portal"))
    unanswered = []
    tried_account = tried_chooser = 0  # attempts; one more of each is allowed after creating an account
    tried_google = False
    created = False
    title_seen = False
    last_filled, last_url = None, None
    claude_tries = {}  # page address -> times Claude picked a button there
    for step in range(10):
        title_seen = title_seen or shows_job_title(page, job)
        if _signin_chooser(page) and not (tried_google and _looks_like_form(page)):
            if tried_chooser >= (2 if created else 1):
                return "needs_input", ["Stuck on the site's sign-in page — use “Finish it myself”."], page
            tried_chooser += 1
            tried_google = True
            ok, msg, page = handle_signin_chooser(page, log)
            if not ok:
                return "needs_input", [msg], page
            continue
        if not tried_google and has_text_control(page, _GOOGLE_ANY):
            # Google offered next to a sign-up form: you want Google whenever it's offered
            tried_google = True
            if not google_signed_in(page.context):
                return "needs_input", [GOOGLE_NEEDED], page
            ok, msg, page = _google_signin(page, log)
            if msg == GOOGLE_PASSWORD:
                return "needs_input", [msg], page
            if ok:
                if not _looks_like_form(page):
                    page = click_apply_button(page, log)
                continue
            log("  Google sign-in didn't work here — carrying on with the site's own form")
        if _account_wall(page):
            if tried_account >= (2 if created else 1):
                return "needs_input", ["Still asked to sign in after creating the account — use “Finish it myself”."], page
            tried_account += 1
            # first time: sign in or create; after creating: sign in with the new account
            result, msg = handle_account(page, profile, job, log, sign_in_only=created)
            if result != "ok":
                return "needs_input", [msg], page
            created = created or tried_account == 1
            page.wait_for_timeout(2000)
            if not _looks_like_form(page) and click_text(page, r"^continue( (your|my) application)?$"):
                page.wait_for_timeout(3000)
            page = click_apply_button(page, log)
            continue
        filled = []

        def log_fill(msg):
            m = re.match(r"^\s+(.+?) -> ", msg)
            if m:
                filled.append(m.group(1))
            log(msg)

        unanswered = fill_fields(page, profile, job, log=log_fill)
        # A sign-up built into the application form (e.g. FDM's "Create a new profile"): its password boxes need
        # your company-site password, or the site never lets you past this page
        empty_pw = page.locator("input[type=password]:visible")
        if any(not (empty_pw.nth(i).input_value() or "") for i in range(min(empty_pw.count(), 4))):
            n = _fill_passwords(page, _site_login()[1])
            if n:
                log(f"  filled {n} password box{'es' if n > 1 else ''} with your company-site password")
        # Same page, same boxes filled again: the site isn't accepting those answers (usually drop-downs).
        # Ask you for them instead of going round in circles.
        if filled and filled == last_filled and page.url == last_url:
            return "needs_input", list(dict.fromkeys(unanswered + filled)), page
        last_filled, last_url = filled, page.url
        tick_required_consents(page, log)
        close_error_popups(page, log)
        if has_text_control(page, SUBMIT_RX, roles=("button",)) and not has_text_control(page, NEXT_RX, roles=("button",)):
            if unanswered:
                return "needs_input", unanswered, page
            if auto_submit and not title_seen:
                log(f"  company site: couldn't see “{job.get('title')}” on the form, so it might be a different job — "
                    "not sending it; check it and submit yourself.")
            elif auto_submit:
                submit_external(page, log)
                return "applied", [], page
            log("  company site: everything filled — ready for you to check and submit.")
            return "ready_for_review", [], page
        before = page.url
        snap = page.locator("body").inner_text()[:3000]
        if not click_text(page, NEXT_RX, roles=("button", "link")):
            if unanswered:
                return "needs_input", unanswered, page
            # Every site names its "next" button differently: let Claude read the page and pick it
            claude_tries[page.url] = claude_tries.get(page.url, 0) + 1
            if claude_tries[page.url] > 2:
                # Claude's button didn't get past this page twice: the site isn't accepting something on it
                from .seek import page_errors, required_from_errors
                errs = page_errors(page)
                # every question still empty on the page — or named in the site's error — becomes a box for you
                empty = fill_fields(page, profile, job, log=lambda *a: None, strict=True)
                return "needs_input", list(dict.fromkeys(unanswered + empty + required_from_errors(errs))) + [
                    f"The site says: {'; '.join(errs)}" if errs else
                    "The site won't go past this page — use “Finish it myself” to see why."], page
            res = _ask_claude_next(page, job, auto_submit, title_seen, log)
            if res in ("applied", "ready_for_review"):
                return res, [], page
            if res != "clicked":
                return "needs_input", [res or "Couldn't work out how to continue on this company's site — "
                                              "use “Finish it myself”."], page
            # (Claude pressed a button: check below that the page really moved on, so it can't loop)
        page.wait_for_timeout(3500)
        if page.url == before and page.locator("body").inner_text()[:3000] == snap:
            # The site didn't move on: ask about the boxes on this page rather than just giving up.
            from .seek import page_errors, required_from_errors
            errs = page_errors(page)
            empty = fill_fields(page, profile, job, log=lambda *a: None, strict=True)
            asks = list(dict.fromkeys(unanswered + empty + filled + required_from_errors(errs)))
            if asks:
                return "needs_input", asks + ([f"The site says: {'; '.join(errs)}"] if errs else []), page
            return "needs_input", [f"The site says: {'; '.join(errs)}" if errs else
                                   "The company's site didn't accept the page — use “Finish it myself”."], page
    return "needs_input", unanswered or ["Went through 10 pages without reaching Submit — click “Finish it myself” "
                                         "to finish the rest"], page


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

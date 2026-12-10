"""Helpers shared by the Seek and LinkedIn modules."""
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


def apply_external(page, profile, job, auto_submit, log):
    """Fill in an application on the company's own website, page by page.
    Returns (status, unanswered, page)."""
    from .formfill import fill_fields
    page.wait_for_timeout(2500)
    log(f"  company site: {page.url[:90]}")
    # Many career pages show the job first with their own "Apply" button.
    if page.locator("input:visible, textarea:visible").count() < 3:
        before = len(page.context.pages)
        if click_text(page, r"^(apply( now| online| here| for this (job|role|position))?|start (your )?application|"
                            r"i'?m interested|begin application)$"):
            page.wait_for_timeout(3500)
            if len(page.context.pages) > before:
                page = page.context.pages[-1]
                page.wait_for_load_state("domcontentloaded")
                page.wait_for_timeout(2000)
    profile = dict(profile, _portal=profile.get("_portal"))
    unanswered = []
    for step in range(10):
        if _account_wall(page):
            return "needs_input", ["This company's site needs you to sign in or create an account — "
                                   "use “Finish it myself”."], page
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
    n_inputs = page.locator("input:visible, textarea:visible").count()
    if n_inputs < 3:
        if click_text(page, r"^(apply( now| for this (job|role|position))?|start (your )?application|i'?m interested)$"):
            page.wait_for_timeout(3000)
    unanswered = fill_fields(page, profile, job, log=log)
    if re.search(r"sign ?in|log ?in|create (an )?account|register", page.content()[:200000], re.I) and \
            page.locator("input[type=password]:visible").count():
        unanswered.insert(0, "This site wants you to sign in / create an account")
    return unanswered

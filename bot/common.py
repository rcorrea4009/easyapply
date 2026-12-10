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

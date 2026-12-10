"""LinkedIn: login, search, Easy Apply, and external 'Apply' links."""
import os
import re
from urllib.parse import quote_plus

from .common import click_text, has_text_control, visible, wait_for_human, fill_external
from .formfill import fill_fields

BASE = "https://www.linkedin.com"
MODAL = "div.jobs-easy-apply-modal, div[role=dialog]"


def _logged_in_url(url):
    return not re.search(r"/login|/checkpoint|/authwall|/uas/|signup", url)


def login(page, log, interactive=True):
    page.goto(BASE + "/feed/", wait_until="domcontentloaded")
    page.wait_for_timeout(2500)
    if _logged_in_url(page.url) and "/feed" in page.url:
        log("LinkedIn: already signed in.")
        return True
    email, pw = os.getenv("LINKEDIN_EMAIL", ""), os.getenv("LINKEDIN_PASSWORD", "")
    log("LinkedIn: signing in…")
    page.goto(BASE + "/login", wait_until="domcontentloaded")
    try:
        if email and pw:
            page.locator("#username").fill(email)
            page.locator("#password").fill(pw)
            page.locator("button[type=submit]").first.click()
            page.wait_for_timeout(5000)
    except Exception as e:
        log(f"LinkedIn: auto sign-in step failed ({e.__class__.__name__}).")
    done = lambda: _logged_in_url(page.url) and "linkedin.com" in page.url
    if done():
        log("LinkedIn: signed in ✓")
        return True
    if not interactive:
        return False
    return wait_for_human(page, done, log, "LinkedIn wants a security check / verification code")


def search(page, keywords, location, pages, easy_only, log):
    jobs = []
    for pg in range(pages):
        url = (f"{BASE}/jobs/search/?keywords={quote_plus(keywords)}&location={quote_plus(location)}"
               f"&f_TPR=r1209600&start={pg * 25}" + ("&f_AL=true" if easy_only else ""))
        log(f"LinkedIn: searching '{keywords}' in '{location}' (page {pg + 1})")
        page.goto(url, wait_until="domcontentloaded")
        try:
            page.wait_for_selector("li[data-occludable-job-id], div[data-job-id]", timeout=15000)
        except Exception:
            log("LinkedIn: no results on this page.")
            break
        # cards render lazily – scroll the results list
        for _ in range(10):
            page.evaluate("""() => { const l = document.querySelector('.jobs-search-results-list, .scaffold-layout__list > div, .scaffold-layout__list');
                                     if (l) l.scrollBy(0, 600); else window.scrollBy(0, 600); }""")
            page.wait_for_timeout(400)
        cards = page.evaluate("""() => Array.from(document.querySelectorAll('li[data-occludable-job-id]')).map(li => {
            const q = s => { const n = li.querySelector(s); return n ? n.innerText.replace(/\\s+/g,' ').trim() : ''; };
            const t = li.querySelector('a.job-card-list__title, a.job-card-container__link, a[href*="/jobs/view/"]');
            return { id: li.getAttribute('data-occludable-job-id'),
                     title: t ? (t.getAttribute('aria-label') || t.innerText).replace(/\\s+/g,' ').replace(/ with verification$/,'').trim() : '',
                     company: q('.artdeco-entity-lockup__subtitle, .job-card-container__primary-description'),
                     location: q('.artdeco-entity-lockup__caption, .job-card-container__metadata-item'),
                     easy: /easy apply/i.test(li.innerText) };
        })""")
        for c in cards:
            if not c.get("id") or not c.get("title"):
                continue
            jobs.append({
                "id": f"li-{c['id']}", "portal": "linkedin", "title": c["title"], "company": c["company"],
                "location": c["location"], "salary": "", "url": f"{BASE}/jobs/view/{c['id']}/",
                "easy_apply": bool(c["easy"]), "search_location": location,
            })
        if len(cards) < 20:
            break
    log(f"LinkedIn: found {len(jobs)} jobs in {location}.")
    return jobs


def get_description(page, job):
    page.goto(job["url"], wait_until="domcontentloaded")
    page.wait_for_timeout(3000)
    try:
        click_text(page, r"^(see more|show more)$", roles=("button",))
    except Exception:
        pass
    loc = page.locator("#job-details, .jobs-description__content, .jobs-box__html-content, .jobs-description")
    text = loc.first.inner_text() if loc.count() else page.locator("main, body").first.inner_text()
    return text.strip()


def _apply_button(page):
    return page.locator("button.jobs-apply-button, a.jobs-apply-button, "
                        ".jobs-apply-button--top-card button, .jobs-s-apply button").first


def submit(page, log):
    """Press Submit on an Easy Apply form the bot already filled."""
    modal = page.locator(MODAL).first
    btn = modal.get_by_role("button", name=re.compile(r"submit application", re.I))
    if not visible(btn):
        return False
    btn.first.click()
    page.wait_for_timeout(3000)
    click_text(page, r"^(done|dismiss)$", roles=("button",))
    log("LinkedIn: application submitted ✓")
    return True


def apply(page, context, job, profile, auto_submit, log, background=False):
    profile = dict(profile, _portal="linkedin")
    page.goto(job["url"], wait_until="domcontentloaded")
    page.wait_for_timeout(3000)
    if has_text_control(page, r"^applied\b|application submitted", roles=("button", "link")) or \
            page.get_by_text(re.compile(r"Applied \d+ (minute|hour|day|week)", re.I)).count():
        return "applied", [], page
    btn = _apply_button(page)
    if not visible(btn):
        return "error", ["No apply button (job may be closed)"], page
    text = (btn.inner_text() or "").lower()

    if "easy apply" not in text:
        log("LinkedIn: this job applies on the company website.")
        if background:
            return "external", ["Applies on the company's own website — open the job and apply there."], page
        try:
            with context.expect_page(timeout=15000) as pinfo:
                btn.click()
            ext = pinfo.value
        except Exception:
            click_text(page, r"^continue$", roles=("button", "link"))  # sometimes a share-profile prompt first
            ext = context.pages[-1]
        un = fill_external(ext, profile, job, log)
        return "ready_for_review", un, ext

    btn.click()
    try:
        page.wait_for_selector(MODAL, timeout=10000)
    except Exception:
        return "error", ["Easy Apply window didn't open"], page

    modal = page.locator(MODAL).first
    unanswered = []
    for step in range(12):
        page.wait_for_timeout(1500)
        unanswered = fill_fields(page, profile, job, root_selector=MODAL, log=log)
        submit = modal.get_by_role("button", name=re.compile(r"submit application", re.I))
        if visible(submit):
            # Don't auto-follow the company
            try:
                fc = modal.locator("label[for='follow-company-checkbox']")
                if visible(fc) and modal.locator("#follow-company-checkbox").is_checked():
                    fc.click()
            except Exception:
                pass
            if unanswered:
                return "needs_input", unanswered, page
            if auto_submit:
                submit.first.click()
                page.wait_for_timeout(3000)
                click_text(page, r"^(done|dismiss)$", roles=("button",))
                log("LinkedIn: application submitted ✓")
                return "applied", [], page
            log("LinkedIn: everything filled — ready for you to check and submit.")
            return "ready_for_review", [], page
        nxt = modal.get_by_role("button", name=re.compile(r"continue to next step|review your application|^next$|^review$", re.I))
        if not visible(nxt):
            return "needs_input", unanswered or ["Couldn't find the Next button"], page
        nxt.first.click()
        page.wait_for_timeout(1500)
        if modal.locator(".artdeco-inline-feedback--error:visible").count():
            errs = modal.locator(".artdeco-inline-feedback--error:visible").all_inner_texts()
            return "needs_input", unanswered or [e.strip() for e in errs][:5], page
    return "needs_input", unanswered or ["Too many steps"], page

"""SEEK: login, search, and Quick Apply."""
import os
import re
from urllib.parse import quote_plus

from .common import click_text, has_text_control, visible, wait_for_human, fill_external
from .formfill import fill_fields


def base():
    return "https://www." + os.getenv("SEEK_DOMAIN", "seek.com.au").strip().replace("www.", "")


def is_logged_in(page):
    page.goto(base() + "/", wait_until="domcontentloaded")
    page.wait_for_timeout(2000)
    return not has_text_control(page, r"^sign in$")


def login(page, log):
    if is_logged_in(page):
        log("SEEK: already signed in.")
        return True
    email, pw = os.getenv("SEEK_EMAIL", ""), os.getenv("SEEK_PASSWORD", "")
    log("SEEK: signing in…")
    click_text(page, r"^sign in$")
    page.wait_for_timeout(3000)
    try:
        if email:
            em = page.locator("input[type=email], input[name=email], #emailAddress").first
            em.wait_for(timeout=15000)
            em.fill(email)
            pwd = page.locator("input[type=password]").first
            if not visible(pwd):
                click_text(page, r"^(continue|next|sign in)$", roles=("button",))
                page.wait_for_timeout(2500)
            if pw and visible(page.locator("input[type=password]")):
                page.locator("input[type=password]").first.fill(pw)
                click_text(page, r"^(sign in|log in|continue)$", roles=("button",))
                page.wait_for_timeout(5000)
    except Exception as e:
        log(f"SEEK: auto sign-in step failed ({e.__class__.__name__}).")
    done = lambda: "seek." in page.url and "login" not in page.url and not has_text_control(page, r"^sign in$")
    if done():
        log("SEEK: signed in ✓")
        return True
    return wait_for_human(page, done, log, "SEEK needs you to finish signing in (code / captcha)")


def search(page, keywords, location, pages, log):
    jobs = []
    for pg in range(1, pages + 1):
        url = f"{base()}/jobs?keywords={quote_plus(keywords)}&where={quote_plus(location)}&page={pg}"
        log(f"SEEK: searching '{keywords}' in '{location}' (page {pg})")
        page.goto(url, wait_until="domcontentloaded")
        try:
            page.wait_for_selector("article[data-job-id], article[data-automation*='Job']", timeout=15000)
        except Exception:
            log("SEEK: no results on this page.")
            break
        cards = page.evaluate("""() => Array.from(document.querySelectorAll('article[data-job-id], article[data-automation$="Job"]')).map(a => {
            const q = s => { const n = a.querySelector(s); return n ? n.innerText.trim() : ''; };
            const link = a.querySelector('a[data-automation="jobTitle"], a[href*="/job/"]');
            const id = a.getAttribute('data-job-id') || (link && (link.href.match(/\\/job\\/(\\d+)/) || [])[1]) || '';
            return { id, title: q('[data-automation="jobTitle"]') || (link ? link.innerText.trim() : ''),
                     company: q('[data-automation="jobCompany"]'),
                     location: Array.from(a.querySelectorAll('[data-automation="jobLocation"]')).map(n => n.innerText.trim()).join(', '),
                     salary: q('[data-automation="jobSalary"]') };
        })""")
        for c in cards:
            if not c.get("id"):
                continue
            jobs.append({
                "id": f"seek-{c['id']}", "portal": "seek", "title": c["title"], "company": c["company"],
                "location": c["location"], "salary": c.get("salary", ""),
                "url": f"{base()}/job/{c['id']}", "easy_apply": None, "search_location": location,
            })
        if not has_text_control(page, r"^next$"):
            break
    log(f"SEEK: found {len(jobs)} jobs in {location}.")
    return jobs


def get_description(page, job):
    page.goto(job["url"], wait_until="domcontentloaded")
    page.wait_for_timeout(2500)
    loc = page.locator('[data-automation="jobAdDetails"]')
    text = loc.first.inner_text() if loc.count() else page.locator("main, body").first.inner_text()
    return text.strip()


def apply(page, context, job, profile, auto_submit, log):
    """Returns (status, unanswered, final_page)."""
    profile = dict(profile, _portal="seek")
    page.goto(job["url"], wait_until="domcontentloaded")
    page.wait_for_timeout(2500)
    btn = page.locator('a[data-automation="job-detail-apply"], [data-automation="job-detail-apply"]').first
    if not visible(btn):
        if has_text_control(page, r"applied|you applied"):
            return "applied", [], page
        log("SEEK: no apply button found.")
        return "error", ["No apply button on the job page"], page
    label = (btn.inner_text() or "").lower()
    quick = "quick" in label

    if not quick:
        log("SEEK: this job applies on the employer's website.")
        with context.expect_page(timeout=15000) as pinfo:
            btn.click()
        ext = pinfo.value
        un = fill_external(ext, profile, job, log)
        return "ready_for_review", un, ext

    btn.click()
    page.wait_for_timeout(3000)
    if "login" in page.url or "oauth" in page.url:
        return "error", ["Not signed in to SEEK"], page

    unanswered = []
    for step in range(10):
        page.wait_for_timeout(1500)
        if profile.get("_tailored"):
            try:
                up = page.get_by_label(re.compile(r"upload a (resum|cv)", re.I))
                if visible(up):
                    up.first.check(force=True)
                    page.wait_for_timeout(500)
            except Exception:
                pass
        # Choose "write a cover letter" if offered so our letter goes in
        try:
            cl = page.get_by_label(re.compile(r"write a cover letter", re.I))
            if visible(cl) and profile.get("cover_letter"):
                cl.first.check(force=True)
                page.wait_for_timeout(500)
        except Exception:
            pass
        unanswered = fill_fields(page, profile, job, log=log)
        if has_text_control(page, r"submit application", roles=("button",)):
            if unanswered:
                return "needs_input", unanswered, page
            if auto_submit:
                click_text(page, r"submit application", roles=("button",))
                page.wait_for_timeout(4000)
                log("SEEK: application submitted ✓")
                return "applied", [], page
            log("SEEK: everything filled — review it in the browser and press Submit.")
            return "ready_for_review", [], page
        before = page.url
        if not click_text(page, r"^continue$", roles=("button",)):
            return "needs_input", unanswered or ["Couldn't find the Continue button"], page
        page.wait_for_timeout(2500)
        if page.url == before and page.locator("[aria-invalid=true]").count():
            return "needs_input", unanswered or ["SEEK says a field is missing"], page
    return "needs_input", unanswered or ["Too many steps"], page

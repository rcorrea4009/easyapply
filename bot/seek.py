"""SEEK: login, search, and Quick Apply."""
import os
import re
from urllib.parse import quote_plus, urlparse

from .common import applied_date, click_text, connection_check, close_error_popups, has_text_control, visible, wait_for_human, fill_external, open_external, apply_external
from .formfill import fill_fields


# SEEK now lives on au.seek.com / nz.seek.com (old seek.com.au / seek.co.nz redirect there).
# We remember whichever site SEEK actually sends us to.
_HOSTS = {}
_NZ = re.compile(r"\b(nz|new zealand|auckland|wellington|christchurch|hamilton|tauranga|dunedin|"
                 r"palmerston north|napier|hastings|nelson|rotorua|new plymouth|whangarei|invercargill|"
                 r"queenstown|porirua|lower hutt|upper hutt|petone|wairarapa|canterbury|otago|waikato|"
                 r"bay of plenty|northland|southland|taranaki|manawatu|hawke'?s bay|marlborough)\b", re.I)


def region_for(location=""):
    if location and _NZ.search(location):
        return "nz"
    if location:
        return "au"
    try:  # no place given: follow your saved locations (all in NZ -> the NZ site)
        from . import store
        saved = [l for l in store.get_settings().get("locations", []) if l.strip()]
        if saved and all(_NZ.search(l) for l in saved):
            return "nz"
    except Exception:
        pass
    return "nz" if "nz" in os.getenv("SEEK_DOMAIN", "").lower() else "au"


def base(region=None):
    region = region or region_for()
    return _HOSTS.get(region) or f"https://{region}.seek.com"


def goto(page, url):
    """page.goto that copes with SEEK redirecting to another of its sites mid-load."""
    try:
        page.goto(url, wait_until="domcontentloaded")
    except Exception as e:
        if "interrupted by another navigation" not in str(e):
            raise
        page.wait_for_load_state("domcontentloaded")
    want, got = urlparse(url), urlparse(page.url)
    if "seek" in got.netloc and got.netloc != want.netloc:
        new_base = f"{got.scheme}://{got.netloc}"
        for r in ("au", "nz"):
            h = want.hostname or ""
            if h.startswith(r + ".") or h.endswith("." + r):
                _HOSTS[r] = new_base
        if want.path not in ("", "/") and got.path != want.path:
            target = new_base + want.path + (("?" + want.query) if want.query else "")
            try:
                page.goto(target, wait_until="domcontentloaded")
            except Exception as e:
                if "interrupted by another navigation" not in str(e):
                    raise
                page.wait_for_load_state("domcontentloaded")


def is_logged_in(page):
    goto(page, base() + "/")
    page.wait_for_timeout(2000)
    return not has_text_control(page, r"^sign in$")


def login(page, log, interactive=True):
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
    if not interactive:
        return False
    return wait_for_human(page, done, log, "SEEK needs you to finish signing in (code / captcha)")


def search(page, keywords, location, pages, log):
    jobs = []
    region = region_for(location)
    # "Wellington NZ" tells us to use SEEK NZ, but SEEK itself only knows "Wellington"
    location = re.sub(r"[\s,]+(nz|new zealand|aus|australia)$", "", location.strip(), flags=re.I) or location
    slug = lambda t: re.sub(r"[^A-Za-z0-9]+", "-", t).strip("-")
    for pg in range(1, pages + 1):
        log(f"SEEK: searching '{keywords}' in '{location}' (page {pg})")
        urls = [f"{base(region)}/jobs?keywords={quote_plus(keywords)}&where={quote_plus(location)}&page={pg}",
                f"{base(region)}/{slug(keywords)}-jobs" + (f"/in-{slug(location)}" if location else "") + f"?page={pg}"]
        found = False
        for url in urls:
            goto(page, url)
            try:
                page.wait_for_selector("article[data-job-id], article[data-automation*='Job']", timeout=15000)
                found = True
                break
            except Exception:
                continue
        if not found:
            log(f"SEEK: no results on this page ({page.url[:80]}).")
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
                "url": f"{base(region)}/job/{c['id']}", "easy_apply": None, "search_location": location,
            })
        if not has_text_control(page, r"^next$"):
            break
    log(f"SEEK: found {len(jobs)} jobs in {location}.")
    return jobs


def get_description(page, job):
    goto(page, job["url"])
    page.wait_for_timeout(2500)
    loc = page.locator('[data-automation="jobAdDetails"]')
    text = loc.first.inner_text() if loc.count() else page.locator("main, body").first.inner_text()
    return text.strip()


def submit(page, log):
    """Press Submit on a Quick Apply form the bot already filled."""
    if not click_text(page, r"submit application", roles=("button",)):
        return False
    page.wait_for_timeout(4000)
    log("SEEK: application submitted ✓")
    return True


def apply(page, context, job, profile, auto_submit, log, background=False):
    """Returns (status, unanswered, final_page)."""
    # SEEK already has your saved resume selected; only upload when we wrote a tailored one.
    profile = dict(profile, _portal="seek", _upload_files=bool(profile.get("_tailored")))
    goto(page, job["url"])
    page.wait_for_timeout(2500)
    when = applied_date(page)  # e.g. "You applied on 29 Nov 2026"
    if when:
        log(f"SEEK: you already applied for this job on {when} — moving it to Applied.")
        return "applied", [], page
    btn = page.locator('a[data-automation="job-detail-apply"], [data-automation="job-detail-apply"]').first
    if not visible(btn):
        if has_text_control(page, r"applied|you applied"):
            return "applied", [], page
        if re.search(r"no longer (advertised|available)|job (ad )?(has )?expired|this job (is )?closed",
                     page.locator("body").inner_text()[:5000], re.I):
            log("SEEK: this job ad has expired — taking it off your list.")
            return "skipped", ["The job ad has expired on SEEK"], page
        if connection_check(page):
            log("SEEK: showing a “checking your connection” page instead of the job.")
            return "error", ["SEEK showed a “checking your connection” page — press Try again"], page
        log("SEEK: no apply button found.")
        return "error", ["No apply button on the job page"], page
    label = (btn.inner_text() or "").lower()
    quick = "quick" in label

    if not quick:
        log("SEEK: this job applies on the employer's website.")
        ext = open_external(page, context, btn.click, log)
        # Company sites don't have your SEEK resume, so always upload your CV there
        return apply_external(ext, dict(profile, _upload_files=True), job, auto_submit, log)

    btn.click()
    page.wait_for_timeout(3000)
    if "login" in page.url or "oauth" in page.url:
        return "error", ["Not signed in to SEEK"], page

    unanswered = []
    retried = set()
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
        close_error_popups(page, log)
        if has_text_control(page, r"submit application", roles=("button",)):
            if unanswered:
                return "needs_input", unanswered, page
            if auto_submit:
                click_text(page, r"submit application", roles=("button",))
                page.wait_for_timeout(4000)
                log("SEEK: application submitted ✓")
                return "applied", [], page
            log("SEEK: everything filled — ready for you to check and submit.")
            return "ready_for_review", [], page
        before, snap = page.url, page.locator("main, body").first.inner_text()[:5000]
        if not click_text(page, r"^continue$", roles=("button",)):
            return "needs_input", unanswered or ["Couldn't find the Continue button"], page
        page.wait_for_timeout(2500)
        if page.url == before and page.locator("main, body").first.inner_text()[:5000] != snap and \
                not page.locator("[aria-invalid=true]").count():
            continue  # same address but a new step showed up
        if page.url == before:
            # SEEK didn't move on, so something on this page wasn't accepted. Say what, instead of retrying.
            errs = page_errors(page)
            # SEEK insists on answers even where questions aren't marked required: list every empty one,
            # so you get a box for each on the Jobs tab.
            empty = fill_fields(page, profile, job, log=log, strict=True)
            if not empty and page.url not in retried:
                # the catch-up pass answered what was missing (e.g. a question not marked as required): try again
                retried.add(page.url)
                if click_text(page, r"^continue$", roles=("button",)):
                    page.wait_for_timeout(2500)
                    continue
            asks = list(dict.fromkeys(unanswered + empty + required_from_errors(errs)))
            if asks:
                return "needs_input", asks, page
            return "needs_input", [("SEEK says: " + "; ".join(errs)) if errs else
                                   "SEEK stayed on the same page after Continue — click “Finish it myself” to see what's missing"], page
    return "needs_input", unanswered or ["Too many pages without reaching Submit — click “Finish it myself” to finish it"], page


def required_from_errors(errs):
    """Pull the questions out of messages like "Do you have X? - Required field" or "X is a required field",
    so you get a box for each one on the Jobs tab even when the bot couldn't find the question on the page."""
    out = []
    for e in errs:
        parts = re.split(r"\s*(?:-|–|—)?\s*(?:(?:is a |is )?required field|please make a selection|"
                         r"please (?:select|choose) an? (?:option|answer)|this field is required|(?:an )?answer is required)\.?",
                         e, flags=re.I)
        for part in parts[:-1]:  # each piece before a "required field" ends with its question
            q = re.split(r":\s+|\bSelect\s+(?=\S)", part)[-1]        # after "...following issues:" / "Please Select Select"
            q = re.sub(r"^[\s*;,.]+|[\s*;,]+$", "", q)
            if 3 < len(q) < 160 and not re.match(r"^(you must|before you|please)", q, re.I):
                out.append(q)
    return list(dict.fromkeys(out))


def page_errors(page):
    """Read the error messages a form shows (e.g. "Please make a selection") and which question each belongs to."""
    try:
        return page.evaluate(r"""() => {
          const seen = new Set(), out = [];
          const add = t => { t = (t || '').replace(/\s+/g, ' ').trim(); if (t && t.length < 200 && !seen.has(t)) { seen.add(t); out.push(t); } };
          for (const el of document.querySelectorAll('[aria-invalid=true]')) {
            const q = (el.labels && el.labels[0] ? el.labels[0].innerText : '') || el.getAttribute('aria-label') || '';
            const msgId = el.getAttribute('aria-describedby');
            const msg = msgId ? msgId.split(' ').map(id => (document.getElementById(id) || {}).innerText || '').join(' ') : '';
            add((q ? q.split('\n')[0] + ' — ' : '') + (msg || 'needs an answer'));
          }
          for (const el of document.querySelectorAll('[role=alert], [data-automation*=error i], [id*=error i], [class*=error i]')) {
            const r = el.getBoundingClientRect();
            if (r.width && r.height && el.innerText.trim().length < 200) add(el.innerText);
          }
          return out.slice(0, 4);
        }""")
    except Exception:
        return []

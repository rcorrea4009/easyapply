"""Jobs you paste in yourself: any link to a job ad or application page (a company's careers site,
Workday, Greenhouse, Lever, PageUp, …). No SEEK or LinkedIn sign-in is needed: the bot opens the link and
fills the application with the same company-site filler used when SEEK/LinkedIn send you elsewhere."""
import hashlib
import re
from urllib.parse import unquote, urlparse

from . import store
from .common import applied_date, apply_external, dismiss_cookie_banner, submit_external

# words in a careers-site address that aren't the company's name
_HOST_NOISE = {"www", "careers", "career", "jobs", "job", "apply", "recruiting", "talent", "boards", "join",
               "myworkdayjobs", "myworkdaysite", "workday", "greenhouse", "lever", "smartrecruiters",
               "pageuppeople", "jobvite", "icims", "taleo", "successfactors", "com", "au", "nz", "co", "io",
               "net", "org", "gov", "edu"}


def job_from_url(url):
    """A job entry for a pasted link, with a best guess at title and company until the page is opened."""
    url = url.strip()
    if not re.match(r"https?://", url, re.I):
        url = "https://" + url
    u = urlparse(url)
    host_bits = [b for b in re.split(r"[.\-]", u.hostname or "") if b and not re.fullmatch(r"wd\d+|\d+", b)]
    company = next((b for b in host_bits if b.lower() not in _HOST_NOISE), "")
    path = [p for p in unquote(u.path).split("/") if p]
    # links straight to the form, e.g. Workday's .../Graduate---Digital-Advisory_JR101738/apply/applyManually
    while path and re.fullmatch(r"(?i)apply(manually|withresume|.*autofill.*)?|autofillwithresume|useMyLastApplication|login|signin|[a-z]{2}-[A-Z]{2}", path[-1]):
        path.pop()
    # e.g. Workday: /AccentureCareers/job/<place>/Developer-Automation-Tester_14862251
    if not company and path:
        company = re.sub(r"(?i)careers?$", "", path[0])
    slug = path[-1] if path else ""
    if re.fullmatch(r"[\w-]*\d{4,}[\w-]*", slug) and len(path) > 1 and not re.search(r"[A-Za-z]{3}", slug):
        slug = path[-2]
    title = re.sub(r"[_-]?(JR|R|REQ)?\d{4,}$", "", slug, flags=re.I)
    title = re.sub(r"\s*-{3}\s*", " - ", re.sub(r"_", " ", title))   # "Graduate---Digital-Advisory" -> "Graduate - Digital Advisory"
    title = re.sub(r"(?<! )-(?! )|\+", " ", title).strip()
    if not title or title.lower() in ("apply", "job", "jobs", "details"):
        title = "Job at " + (company.title() or u.hostname or "company site")
    return {
        "id": "direct-" + hashlib.sha1(url.encode()).hexdigest()[:12],
        "portal": "direct",
        "url": url,
        "title": title[:120],
        "company": company[:1].upper() + company[1:],
        "location": "",
        "easy_apply": False,
        "status": "new",
    }


def is_logged_in(page):
    return True


def login(page, log, interactive=True):
    return True  # nothing to sign in to; company-site accounts are handled while applying


def _details(page):
    """Title / company / location as the page shows them."""
    return page.evaluate(r"""() => {
      const t = s => { const e = document.querySelector(s); return e ? (e.content || e.innerText || '').trim() : ''; };
      return {
        title: t('[data-automation-id=jobPostingHeader]') || t('h1') || t('meta[property="og:title"]'),
        company: t('meta[property="og:site_name"]'),
        location: t('[data-automation-id=locations] dd') || t('[data-automation-id=locations]'),
      };
    }""")


def _refresh_details(page, job):
    try:
        d = _details(page)
    except Exception:
        return
    upd = {}
    if d.get("title") and 2 < len(d["title"]) < 150 and not re.search(r"(?i)sign ?in|log ?in|error|create (an )?account|^apply|my information|start your application", d["title"]):
        upd["title"] = d["title"].splitlines()[0]
    if d.get("company") and len(d["company"]) < 60 and not job.get("company"):
        upd["company"] = d["company"]
    if d.get("location") and len(d["location"]) < 120:
        upd["location"] = re.sub(r"(?i)^locations?\s*", "", d["location"]).splitlines()[0]
    if upd:
        store.update_job(job["id"], **upd)
        job.update(upd)


def get_description(page, job):
    page.goto(job["url"], wait_until="domcontentloaded")
    page.wait_for_timeout(4000)  # Workday and friends draw the page with scripts after it loads
    _refresh_details(page, job)
    loc = page.locator("[data-automation-id=jobPostingDescription], main, article")
    text = loc.first.inner_text() if loc.count() else page.locator("body").inner_text()
    return text.strip()


def submit(page, log):
    return submit_external(page, log)


def apply(page, context, job, profile, auto_submit, log, background=False):
    """Returns (status, unanswered, final_page)."""
    page.goto(job["url"], wait_until="domcontentloaded")
    page.wait_for_timeout(4000)
    try:
        dismiss_cookie_banner(page, log)
    except Exception:
        pass
    _refresh_details(page, job)
    when = applied_date(page)
    if when:
        log(f"You already applied for this job on {when} — moving it to Applied.")
        return "applied", [], page
    if re.search(r"no longer (advertised|available|accepting)|job (ad |posting )?(has )?(expired|closed)|"
                 r"this (job|position|role) (is |has been )?(closed|filled)|page (you're looking for )?(doesn't|does not) exist",
                 page.locator("body").inner_text()[:5000], re.I):
        log("This job is closed or the link no longer works.")
        return "skipped", ["The job is closed or the link no longer works"], page
    # the company site doesn't have your CV, so always upload it
    return apply_external(page, dict(profile, _portal="direct", _upload_files=True), job, auto_submit, log)

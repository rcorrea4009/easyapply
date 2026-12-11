"""One background thread owns the browser. The website sends it tasks through a queue."""
import os
import queue
import re
import threading
import time
import traceback
from datetime import date, datetime
from pathlib import Path

from . import answerer, direct, formfill, store, seek, linkedin, tailor

MODULES = {"seek": seek, "linkedin": linkedin, "direct": direct}
from .common import applied_date, google_signed_in, submit_external, wait_for_human

PROFILE_DIR = Path(__file__).resolve().parent.parent / "data" / "browser_profile"


class Worker:
    def __init__(self):
        self.q = queue.Queue()
        self.log_lines = []
        self.busy = ""
        self._ctx = None
        self._pw = None
        self._pdf = None
        self._visible = False      # True only while a site needs you to sign in
        self._bad_key = None       # Claude key that was rejected (so we stop retrying it)
        self.review_pages = {}     # job_id -> filled-in page waiting for your OK
        self._show_browser = None  # visible window for "Finish it myself"
        self.logged_in = {"seek": False, "linkedin": False}
        threading.Thread(target=self._run, daemon=True).start()

    # ── logging ─────────────────────────────────────────────
    def log(self, msg):
        line = f"{datetime.now():%H:%M:%S}  {msg}"
        print(line, flush=True)
        self.log_lines.append(line)
        del self.log_lines[:-400]

    # ── public API (called from Flask) ──────────────────────
    def submit(self, kind, **kw):
        self.q.put((kind, kw))
        return self.q.qsize()

    # ── browser ─────────────────────────────────────────────
    def _context(self):
        if self._ctx is not None:
            try:
                self._ctx.pages  # still alive?
                return self._ctx
            except Exception:
                self._ctx = None
        from playwright.sync_api import sync_playwright
        if self._pw is None:
            self._pw = sync_playwright().start()
        headless = bool(store.get_settings().get("background", True)) and not self._visible
        kw = dict(user_data_dir=str(PROFILE_DIR), headless=headless,
                  args=["--disable-blink-features=AutomationControlled"])
        if headless:
            kw["viewport"] = {"width": 1366, "height": 900}
            kw["user_agent"] = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
        else:
            kw["viewport"] = None
            kw["args"].append("--start-maximized")
        if os.getenv("CHROME_PATH"):
            kw["executable_path"] = os.getenv("CHROME_PATH")
        try:
            self._ctx = self._pw.chromium.launch_persistent_context(channel="chrome", **kw)
        except Exception:
            self._ctx = self._pw.chromium.launch_persistent_context(**kw)
        self._ctx.set_default_timeout(20000)
        self.log("Browser started " + ("in the background." if headless else "in a visible window.")
                 + " (Sign-ins are remembered in data/browser_profile.)")
        return self._ctx

    def _pdf_browser(self):
        """Separate invisible browser used only to turn the CV/letter into PDFs."""
        self._context()
        if self._pdf is None or not self._pdf.is_connected():
            try:
                self._pdf = self._pw.chromium.launch(headless=True)
            except Exception:
                self._pdf = self._pw.chromium.launch(headless=True, channel="chrome")
        return self._pdf

    def _tailor(self, job, force=False):
        """Write a tailored CV + cover letter for a job. Returns (cv_path, letter_path, text) or None."""
        profile = store.get_profile()
        if not force and job.get("docs_ready"):
            d = tailor.load(job["id"])
            if d:
                cv, cl = tailor.render(self._pdf_browser(), job, d, profile)
                return cv, cl, d["cover_letter"]
        self.busy = f"Writing CV & letter: {job['title']}"
        mod = MODULES.get(job["portal"], direct)
        if not self._ensure_login(job["portal"]):
            return None
        page = self._context().new_page()
        try:
            desc = mod.get_description(page, job)
            if applied_date(page) or re.search(r"no longer (advertised|available)|job (ad )?(has )?expired",
                                               page.locator("body").inner_text()[:5000], re.I):
                return None  # applied before / ad expired — don't spend a Claude call writing documents for it
        finally:
            page.close()
        (tailor.job_dir(job["id"]) / "description.txt").write_text(desc, encoding="utf-8")  # for answering questions
        data = tailor.write_documents(job, desc, profile, log=self.log)
        cv, cl = tailor.render(self._pdf_browser(), job, data, profile)
        store.update_job(job["id"], docs_ready=True, match_notes=data.get("match_notes", ""))
        self.log(f"  ✓ tailored CV and cover letter saved ({cv.parent})")
        return cv, cl, data["cover_letter"]

    def _rerender(self, job_id):
        job = next((j for j in store.get_jobs() if j["id"] == job_id), None)
        d = tailor.load(job_id)
        if job and d:
            tailor.render(self._pdf_browser(), job, d, store.get_profile())
            self.log(f"Updated PDFs for {job['title']}.")

    def _page(self):
        ctx = self._context()
        return ctx.pages[0] if ctx.pages else ctx.new_page()

    def _restart_browser(self, visible):
        try:
            if self._ctx is not None:
                self._ctx.close()
        except Exception:
            pass
        self._ctx = None
        self.review_pages.clear()
        self._visible = visible

    def _google_login(self):
        """Open a visible window for you to sign in to Google once, so sites with "Sign in with Google" just work.
        You type your Google password yourself; the bot never sees it."""
        self.busy = "Waiting for you to sign in to Google"
        if google_signed_in(self._context()):
            self.log("Google: the bot's browser is already signed in to Google ✓")
            return
        self.log("Google: opening a Chrome window — sign in to your Google account there.")
        self._restart_browser(visible=True)
        page = self._page()
        page.goto("https://accounts.google.com/", wait_until="domcontentloaded")
        ok = wait_for_human(page, lambda: google_signed_in(page.context), self.log,
                            "Sign in to Google in the window that just opened", timeout=600)
        self._restart_browser(visible=False)   # back to the background
        self.log("Google: signed in ✓ — sites offering “Sign in with Google” will use it." if ok else
                 "Google: not signed in, so the bot keeps using email sign-ups.")

    def _ensure_login(self, portal):
        if portal == "google":
            self._google_login()
            return True
        if portal not in ("seek", "linkedin"):
            return True  # a link you pasted: no job-board sign-in needed
        if self.logged_in.get(portal):
            return True
        mod = MODULES[portal]
        hidden = bool(store.get_settings().get("background", True)) and not self._visible
        ok = mod.login(self._page(), self.log, interactive=not hidden)
        if not ok and hidden:
            name = "SEEK" if portal == "seek" else "LinkedIn"
            self.log(f"{name} wants you to sign in yourself — opening a Chrome window just for that.")
            self._restart_browser(visible=True)
            ok = mod.login(self._page(), self.log, interactive=True)
            self._restart_browser(visible=False)   # back to the background
            if ok:
                ok = mod.login(self._page(), self.log, interactive=False)
        self.logged_in[portal] = ok
        return ok

    # ── main loop ───────────────────────────────────────────
    def _run(self):
        while True:
            kind, kw = self.q.get()
            self.busy = self.busy or "Working…"
            try:
                if kind == "login":
                    self.busy = f"Signing in to {kw['portal']}"
                    self.logged_in[kw["portal"]] = False
                    self._ensure_login(kw["portal"])
                elif kind == "search":
                    self._search()
                elif kind == "apply":
                    self._apply(kw["job_id"])
                elif kind == "submit":
                    self._submit(kw["job_id"])
                elif kind == "finish":
                    self._finish_visible(kw["job_id"])
                elif kind == "tailor":
                    job = next((j for j in store.get_jobs() if j["id"] == kw["job_id"]), None)
                    if job:
                        self.log(f"→ Writing CV & letter for {job['title']} — {job['company']}")
                        self._tailor(job, force=kw.get("force", False))
                elif kind == "rerender":
                    self._rerender(kw["job_id"])
            except Exception as e:
                self.log(f"✖ {kind} failed: {e}")
                traceback.print_exc()
            finally:
                self.busy = "" if self.q.empty() else self.busy

    def _search(self):
        s = store.get_settings()
        if not s["keywords"].strip():
            self.log("Add job keywords in Settings first.")
            return
        locations = [l.strip() for l in s["locations"] if l.strip()] or [""]
        total = 0
        for portal in ("seek", "linkedin"):
            if not s["portals"].get(portal):
                continue
            self.busy = f"Searching {portal}"
            if not self._ensure_login(portal):
                self.log(f"Skipping {portal}: not signed in.")
                continue
            # "graduate tester, junior qa test" = one search per phrase, not one search for all the words
            phrases = [k.strip() for k in s["keywords"].split(",") if k.strip()]
            for loc in locations:
                for kw in phrases:
                    page = self._page()
                    try:
                        if portal == "seek":
                            jobs = seek.search(page, kw, loc, int(s["pages_per_search"]), self.log)
                        else:
                            jobs = linkedin.search(page, kw, loc, int(s["pages_per_search"]),
                                                   s["easy_apply_only"], self.log)
                    except Exception as e:
                        self.log(f"✖ {portal} search for '{kw}' in '{loc}' failed: "
                                 f"{str(e).splitlines()[0][:160]} — moving on.")
                        continue
                    total += store.upsert_jobs(jobs)
        self.log(f"Search finished — {total} new jobs added.")

    def _apply(self, job_id, submit_now=False):
        job = next((j for j in store.get_jobs() if j["id"] == job_id), None)
        if not job:
            return
        s, profile = store.get_settings(), store.get_profile()
        if store.applied_today() >= int(s["max_per_day"]):
            self.log(f"Daily limit of {s['max_per_day']} applications reached — skipping {job['title']}.")
            return
        if profile.get("resume_path") and not Path(profile["resume_path"]).exists():
            self.log(f"⚠ Resume file not found: {profile['resume_path']}")
        self.busy = f"Applying: {job['title']} @ {job['company']}"
        self.log(f"→ Applying to {job['title']} — {job['company']} ({job['portal']})")
        old = self.review_pages.pop(job_id, None)
        if old:
            try:
                old.close()
            except Exception:
                pass
        store.update_job(job_id, status="applying")
        if not self._ensure_login(job["portal"]):
            store.update_job(job_id, status="error", note="Not signed in")
            return
        key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        if s.get("tailor_docs") and key and key == self._bad_key:
            self.log("  (Claude key in .env was rejected earlier — using your standard CV and letter.)")
        elif s.get("tailor_docs") and key:
            try:
                res = self._tailor(job)
            except Exception as e:
                res = None
                if "401" in str(e) or "authentication" in str(e).lower():
                    self._bad_key = key
                    self.log("  ⚠ Claude rejected the ANTHROPIC_API_KEY in your .env (wrong or disabled key). "
                             "Using your standard CV and letter until you fix it.")
                else:
                    self.log(f"  ⚠ couldn't write tailored documents ({e}) — using your standard CV and letter.")
            if res:
                cv, cl, letter = res
                profile = dict(profile, resume_path=str(cv), cover_letter_path=str(cl),
                               cover_letter=letter, _tailored=True)
        ctx = self._context()
        page = ctx.new_page()  # own tab, so half-done applications stay open for you
        mod = MODULES.get(job["portal"], direct)
        background = bool(s.get("background", True)) and not self._visible
        formfill.SEEN_OPTIONS.clear()
        answerer.start(job, store.get_profile())  # your real CV, not the tailored one
        try:
            status, unanswered, final_page = mod.apply(page, ctx, job, profile, bool(s["auto_submit"]) or submit_now,
                                                       self.log, background=background)
        except Exception as e:
            status, unanswered, final_page = "error", [f"{e.__class__.__name__}: {str(e)[:120]}"], page
        fields = {"status": status, "unanswered": unanswered, "updated": time.strftime("%Y-%m-%d %H:%M"),
                  # the choices offered for each unanswered question, shown as a drop-down on the Jobs tab
                  "question_options": {q: formfill.SEEN_OPTIONS[q] for q in unanswered if q in formfill.SEEN_OPTIONS}}
        if status == "applied":
            # Use the date the site shows ("You applied on 29 Nov 2026") when it's an earlier application.
            try:
                shown = applied_date(final_page)
            except Exception:
                shown = None
            fields["applied_on"] = shown or date.today().isoformat()
            try:
                page.close()
                if final_page is not page:
                    final_page.close()
            except Exception:
                pass
        try:
            fields["company_site"] = ("seek.com" not in final_page.url and "linkedin.com" not in final_page.url)
        except Exception:
            pass
        if status != "applied":
            try:
                fields["stop_url"] = final_page.url
            except Exception:
                pass
        if status == "ready_for_review":
            self.review_pages[job_id] = final_page
            try:
                final_page.screenshot(path=str(tailor.job_dir(job_id) / "review.png"), full_page=True)
                fields["review_shot"] = True
            except Exception:
                pass
        elif background and status != "applied":
            for pg_ in {page, final_page}:
                try:
                    pg_.close()
                except Exception:
                    pass
        store.update_job(job_id, **fields)
        if unanswered:
            self.log("  needs your answer: " + "; ".join(unanswered[:6]))
        self.log(f"   status: {status}")


    def _submit(self, job_id):
        """You pressed Submit on the website: press it on the filled-in form."""
        job = next((j for j in store.get_jobs() if j["id"] == job_id), None)
        if not job:
            return
        mod = MODULES.get(job["portal"], direct)
        page = self.review_pages.pop(job_id, None)
        ok = False
        if page is not None:
            self.busy = f"Submitting: {job['title']}"
            try:
                ok = submit_external(page, self.log) if job.get("company_site") else mod.submit(page, self.log)
            except Exception as e:
                self.log(f"  submit failed: {e}")
        if ok:
            store.update_job(job_id, status="applied", applied_on=date.today().isoformat(), unanswered=[])
            try:
                page.close()
            except Exception:
                pass
            return
        # The filled-in form is gone (app restarted etc.) – fill it again and submit straight away.
        self.log("  re-filling the form and submitting…")
        self._apply(job_id, submit_now=True)


    def _finish_visible(self, job_id):
        """Open a visible Chrome window, fill the application again and stop where you need to take over."""
        job = next((j for j in store.get_jobs() if j["id"] == job_id), None)
        if not job:
            return
        self.busy = f"Opening {job['title']} for you"
        if not self._ensure_login(job["portal"]):
            return
        state = self._context().storage_state()          # your sign-ins, copied to the new window
        if self._show_browser is None or not self._show_browser.is_connected():
            kw = dict(headless=False, args=["--start-maximized"])
            if os.getenv("CHROME_PATH"):
                kw["executable_path"] = os.getenv("CHROME_PATH")
            try:
                self._show_browser = self._pw.chromium.launch(channel="chrome", **kw)
            except Exception:
                self._show_browser = self._pw.chromium.launch(**kw)
        vctx = self._show_browser.new_context(storage_state=state, no_viewport=True)
        page = vctx.new_page()
        profile = store.get_profile()
        d = tailor.load(job_id)
        if d and job.get("docs_ready"):
            cv, cl = tailor.render(self._pdf_browser(), job, d, profile)
            profile = dict(profile, resume_path=str(cv), cover_letter_path=str(cl),
                           cover_letter=d["cover_letter"], _tailored=True)
        mod = MODULES.get(job["portal"], direct)
        self.log(f"→ Opening {job['title']} in a Chrome window — answer what's left and press Submit there.")
        try:
            status, unanswered, _ = mod.apply(page, vctx, job, profile, False, self.log, background=False)
            if unanswered:
                self.log("  still needs: " + "; ".join(unanswered[:6]))
            self.log(f"  stopped at: {status}")
        except Exception as e:
            self.log(f"  stopped early ({str(e).splitlines()[0][:100]}) — carry on in the window.")
        try:
            page.bring_to_front()
        except Exception:
            pass
        self.log("  When you've submitted it, click “I submitted it” on the Jobs tab.")


WORKER = None


def get_worker():
    global WORKER
    if WORKER is None:
        WORKER = Worker()
    return WORKER

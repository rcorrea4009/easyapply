"""One background thread owns the browser. The website sends it tasks through a queue."""
import os
import queue
import re
import threading
import time
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path

from . import answerer, common, direct, formfill, inbox, jobfilter, learner, orchestrator as orch, screener, store, seek, linkedin, tailor, verifier
from .common import (GOOGLE_NEEDED, GOOGLE_PASSWORD, applied_date, connection_check, google_signed_in,
                     submit_external, wait_for_human)

MODULES = {"seek": seek, "linkedin": linkedin, "direct": direct}

PROFILE_DIR = Path(__file__).resolve().parent.parent / "data" / "browser_profile"

_NZ = re.compile(r"\bNZ\b|New Zealand|Wellington|Auckland|Christchurch|Hamilton|Tauranga|Dunedin|"
                 r"Palmerston North|Napier|Nelson|Lower Hutt|Porirua|Upper Hutt", re.I)


def is_nz(job):
    """A New Zealand job (these get applied to first)."""
    url = (job.get("url") or "").lower()
    if "nz.seek.com" in url or ".co.nz" in url or ".nz/" in url:
        return True
    if "au.seek.com" in url or ".com.au" in url:
        return False
    return bool(_NZ.search(f"{job.get('location') or ''} {job.get('search_location') or ''}"))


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
        self._windowed = False     # a site blocked the hidden browser, so use a minimized window from now on
        self._google_asked = False # opened the Google sign-in window already (ask only once per run)
        self.fill_logs = {}        # job_id -> [{field, value, source}] of the last attempt (for the Verifier)
        self._recover_interrupted_submits()
        self._autopilot_lock = threading.Lock()
        self._autopilot_now = False
        self._inbox_now = False
        self._inbox_lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._autopilot_loop, daemon=True).start()

    # ── Autopilot (its own thread; it only queues work for the browser thread) ──
    def run_autopilot_now(self):
        if self._autopilot_lock.locked():
            return {"started": False, "why": "Autopilot is already running."}
        self._autopilot_now = True
        return {"started": True}

    def check_inbox_now(self):
        if not inbox.configured():
            return {"started": False, "why": "Add EMAIL_ADDRESS and EMAIL_APP_PASSWORD to your .env file first."}
        if self._inbox_lock.locked():
            return {"started": False, "why": "Already checking your email."}
        self._inbox_now = True
        return {"started": True}

    def _check_inbox(self):
        """Inbox agent (runs on the Autopilot thread; only link-opening needs the browser)."""
        with self._inbox_lock:
            try:
                mails = inbox.fetch(log=self.log)
            except Exception as e:
                msg = str(e)
                hint = (" Gmail needs an app password (not your normal password): see Accounts → Email."
                        if "AUTHENTICATIONFAILED" in msg.upper() or "invalid credentials" in msg.lower() else "")
                self.log(f"✖ Inbox: couldn't read your email ({e.__class__.__name__}: {msg[:120]}).{hint}")
                st = store._read("inbox.json", {})
                st["last_error"] = f"{msg[:200]}{hint}"
                st["last_try"] = datetime.now().isoformat(timespec="seconds")
                store._write("inbox.json", st)
                return
            acts = inbox.process(mails, log=self.log)
            st = store._read("inbox.json", {})
            st.pop("last_error", None)
            store._write("inbox.json", st)
            for n in acts["news"]:
                self.log(f"🎉 {n['kind'].title()}: {n['title']} at {n['company']} — “{n['subject'][:80]}”")
            for v in acts["verify"]:
                self.submit("open_link", job_id=v["job"], link=v["link"])
            for jid in acts["learn"]:
                inbox.learn_from_decline(jid, log=self.log)

    def _open_verification(self, job_id, link):
        """Open an account-verification link from your email, then try the application again."""
        job = next((j for j in store.get_jobs() if j["id"] == job_id), None)
        if not job:
            return
        self.busy = f"Confirming your account for {job.get('company')}"
        page = self._context().new_page()
        try:
            page.goto(link, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(4000)
            self.log(f"  ✓ opened the account confirmation link for {job.get('company')} — trying the application again")
        except Exception as e:
            self.log(f"  couldn't open the confirmation link ({e.__class__.__name__})")
            return
        finally:
            try:
                page.close()
            except Exception:
                pass
        orch.event(job_id, "inbox", "verified")
        if job.get("status") in ("needs_input", "blocked", "error"):
            store.update_job(job_id, status="queued", unanswered=[])
            self.submit("apply", job_id=job_id)

    def _autopilot_loop(self):
        last_inbox = 0.0
        while True:
            time.sleep(20)
            try:
                if inbox.configured() and store.get_settings().get("email_check", True) and \
                        (self._inbox_now or time.time() - last_inbox > 2 * 3600):
                    self._inbox_now = False
                    last_inbox = time.time()
                    self._check_inbox()
            except Exception as e:
                self.log(f"✖ Inbox check failed: {e}")
                traceback.print_exc()
            try:
                s = store.get_settings()
                due = manual = self._autopilot_now
                if s.get("autopilot") and not due:
                    now = datetime.now()
                    state = store._read("autopilot.json", {})
                    for slot in re.findall(r"(\d{1,2})[:.](\d{2})", s.get("autopilot_times", "")):
                        at = now.replace(hour=int(slot[0]) % 24, minute=int(slot[1]), second=0, microsecond=0)
                        key = at.strftime("%Y-%m-%d %H:%M")
                        if at <= now < at + timedelta(hours=3) and not state.get(key):
                            state[key] = True
                            store._write("autopilot.json", {k: v for k, v in state.items() if k[:10] >= (now - timedelta(days=7)).strftime("%Y-%m-%d")})
                            due = True
                            break
                if due:
                    self._autopilot_now = False
                    with self._autopilot_lock:
                        self._autopilot_run(manual=manual)
            except Exception as e:
                self.log(f"✖ Autopilot stopped this run: {e}")
                traceback.print_exc()

    def _wait_idle(self, timeout=1800):
        end = time.time() + timeout
        time.sleep(2)
        while (self.q.qsize() or self.busy) and time.time() < end:
            time.sleep(2)

    def _wait_job(self, job_id, timeout=1800):
        end = time.time() + timeout
        while time.time() < end:
            time.sleep(3)
            j = next((x for x in store.get_jobs() if x["id"] == job_id), None)
            if not j or j.get("status") not in ("queued", "applying", "submitting"):
                return j
        return None

    def _autopilot_run(self, manual=False):
        s = store.get_settings()
        if orch.quiet_now(s):
            self.log("Autopilot: quiet hours — not applying now.")
            return
        self.log("🛫 Autopilot: searching for new jobs…")
        orch.event("-", "orchestrator", "autopilot_start")
        self.submit("search")
        self._wait_idle()
        done = {"applied": 0, "ready_for_review": 0, "needs_input": 0, "skipped": 0, "other": 0, "paused": 0}
        # New jobs, plus "queued" ones left over from before a restart (the queue is idle now, so
        # nothing else is handling them). New Zealand jobs go first, then everything else.
        todo = [j for j in store.get_jobs() if j.get("status") in ("new", "queued")]
        todo.sort(key=lambda j: 0 if is_nz(j) else 1)
        if todo:
            nz = sum(1 for j in todo if is_nz(j))
            self.log(f"Autopilot: {len(todo)} jobs to try — {nz} in New Zealand first, then {len(todo) - nz} others.")
        for job in todo:
            s = store.get_settings()
            if not manual and not s.get("autopilot"):
                self.log("Autopilot was switched off — stopping.")
                break
            if store.applied_today() >= int(s["max_per_day"]):
                self.log(f"Autopilot: daily limit of {s['max_per_day']} reached.")
                break
            if orch.quiet_now(s):
                self.log("Autopilot: quiet hours started — stopping for now.")
                break
            if not orch.autopilot_healthy():
                store.save_settings({"autopilot": False})
                msg = ("Autopilot switched itself off: more than half of the last 10 applications failed. "
                       "Look at the errors on the Jobs tab, then switch it back on.")
                self.log("⛔ " + msg)
                orch.event("-", "orchestrator", "autopilot_off", msg)
                break
            if orch.site_paused(job.get("site_host") or orch.host_of(job["url"])):
                done["paused"] += 1
                continue
            store.update_job(job["id"], autopilot=True, status="queued")
            self.submit("apply", job_id=job["id"])
            j = self._wait_job(job["id"]) or {}
            st = j.get("status", "other")
            done[st if st in done else "other"] += 1
            if st == "applied":
                gap = orch.next_gap()
                self.log(f"Autopilot: next application in {gap // 60} min {gap % 60} s")
                orch.wait_until(time.time() + gap)
            else:
                time.sleep(10)
        summary = (f"Autopilot done: {done['applied']} sent, {done['ready_for_review']} waiting for your check, "
                   f"{done['needs_input']} need your answer, {done['skipped']} skipped, {done['other']} other"
                   + (f", {done['paused']} left for later because their site is paused." if done["paused"] else "."))
        self.log("🛬 " + summary)
        orch.event("-", "orchestrator", "autopilot_done", summary)

    def _recover_interrupted_submits(self):
        """The app stopped while pressing Submit: never send again blindly, ask you to check first."""
        for j in store.get_jobs():
            if j.get("status") == "submitting":
                store.update_job(j["id"], status="needs_input", submit_uncertain=True, unanswered=[
                    "The app stopped while sending this application. Check your email or the site, then "
                    "mark it applied, or press Apply to send it again."])
                orch.event(j["id"], "orchestrator", "needs_input", "interrupted during submit")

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
        headless = bool(store.get_settings().get("background", True)) and not (self._visible or self._windowed)
        kw = dict(user_data_dir=str(PROFILE_DIR), headless=headless,
                  args=["--disable-blink-features=AutomationControlled"])
        if headless:
            kw["viewport"] = {"width": 1366, "height": 900}
            kw["user_agent"] = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
        else:
            kw["viewport"] = None
            # sites that block hidden browsers get a real window, kept minimized so it stays out of your way
            kw["args"].append("--start-minimized" if self._windowed and not self._visible else "--start-maximized")
        if os.getenv("CHROME_PATH"):
            kw["executable_path"] = os.getenv("CHROME_PATH")
        try:
            self._ctx = self._pw.chromium.launch_persistent_context(channel="chrome", **kw)
        except Exception:
            self._ctx = self._pw.chromium.launch_persistent_context(**kw)
        self._ctx.set_default_timeout(20000)
        common.WINDOW = None if headless else ("visible" if self._visible or "--start-maximized" in kw["args"] else "minimized")
        self.log("Browser started " + ("in the background." if headless else "in a visible window.")
                 + " (Sign-ins are remembered in data/browser_profile.)")
        return self._ctx

    def _pdf_browser(self):
        """Separate invisible browser used only to turn the CV/letter into PDFs."""
        self._context()
        if self._pdf is None or not self._pdf.is_connected():
            try:
                kw = {"executable_path": os.getenv("CHROME_PATH")} if os.getenv("CHROME_PATH") else {}
                self._pdf = self._pw.chromium.launch(headless=True, **kw)
            except Exception:
                self._pdf = self._pw.chromium.launch(headless=True, channel="chrome")
        return self._pdf

    def _tailor(self, job, force=False):
        """Write a tailored CV + cover letter for a job. Returns (cv_path, letter_path, text) or None."""
        profile = store.get_profile()
        if not force and job.get("docs_ready"):
            d = tailor.load(job["id"])
            # A rejection taught something new (or you approved a writing rule) since these were written, and
            # they haven't been sent or edited by you: write them again with what was learned.
            stale = (d and d.get("stamp") != tailor.stamp() and not d.get("edited") and tailor.available()
                     and job.get("status") not in ("applied", "submitting"))
            if d and stale:
                self.log("  rewriting the CV for this job with what recent replies taught…")
                try:
                    return self._write_docs(job, profile)
                except Exception as e:
                    self.log(f"  couldn't rewrite it ({str(e)[:120]}) — using the version written earlier")
            if d:
                cv, cl = tailor.render(self._pdf_browser(), job, d, profile)
                return cv, cl, d["cover_letter"]
        return self._write_docs(job, profile)

    def _write_docs(self, job, profile):
        self.busy = f"Writing CV & letter: {job['title']}"
        desc = self._description(job)
        if desc is None:
            return None  # applied before / ad expired — don't spend a Claude call writing documents for it
        musts = (job.get("screen") or {}).get("must_haves") or []
        if musts:   # what the Screener found matters most in this ad
            desc += "\n\nMost important requirements in this ad (address the ones the CV genuinely shows):\n" + \
                    "\n".join(f"- {m}" for m in musts)
        data = tailor.write_documents(job, desc, profile, log=self.log)
        cv, cl = tailor.render(self._pdf_browser(), job, data, profile)
        store.update_job(job["id"], docs_ready=True, match_notes=data.get("match_notes", ""), match=data.get("match"))
        self.log(f"  ✓ tailored CV and cover letter saved ({cv.parent})")
        return cv, cl, data["cover_letter"]

    def _description(self, job):
        """The job ad's text (fetched once, kept in the job's folder). None if expired or applied before."""
        f = tailor.job_dir(job["id"]) / "description.txt"
        if f.exists() and f.stat().st_size > 200:
            return f.read_text(encoding="utf-8", errors="ignore")
        mod = MODULES.get(job["portal"], direct)
        if not self._ensure_login(job["portal"]):
            return None
        page = self._context().new_page()
        try:
            desc = mod.get_description(page, job)
            if applied_date(page) or re.search(r"no longer (advertised|available)|job (ad )?(has )?expired",
                                               page.locator("body").inner_text()[:5000], re.I):
                return None
        finally:
            page.close()
        f.write_text(desc, encoding="utf-8")   # also read by the question answerer
        return desc

    def _screen(self, job, settings, profile):
        """Screener. Returns True to go ahead with the application."""
        if job.get("screen") or job.get("screen_override") or not settings.get("screen_jobs", True):
            return True
        self.busy = f"Screening: {job['title']}"
        try:
            desc = self._description(job)
        except Exception as e:
            self.log(f"  Screener: couldn't read the job ad ({e.__class__.__name__}) — applying anyway")
            return True
        if desc is None:
            return True   # the portal's own apply step reports expired / already applied
        res = screener.screen(job, desc, profile, settings, log=self.log)
        store.update_job(job["id"], screen=res, fit_score=res.get("fit_score"))
        orch.event(job["id"], "screener", res["decision"], "; ".join(res.get("reasons", []))[:300],
                   fit=res.get("fit_score"))
        score = f" (fit {res['fit_score']}/100)" if res.get("fit_score") is not None else ""
        if res["decision"] == "skip":
            self.log(f"  Screener: not a fit{score} — " + "; ".join(res["reasons"])[:200])
            store.update_job(job["id"], status="not_a_fit", unanswered=res["reasons"][:3])
            return False
        if res["decision"] == "ask":
            self.log(f"  Screener: needs to know something first{score}: " + "; ".join(res["missing_facts"]))
            store.update_job(job["id"], status="needs_input", unanswered=res["missing_facts"][:5])
            return False
        self.log(f"  Screener: apply{score}" + (f" — {res['reasons'][0]}" if res.get("reasons") else ""))
        return True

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

    def _chrome_exe(self):
        """The Chrome the bot's browser uses, so a normal window can open the same profile."""
        if os.getenv("CHROME_PATH"):
            return os.getenv("CHROME_PATH")
        for base in (os.getenv("ProgramFiles"), os.getenv("ProgramFiles(x86)"), os.getenv("LOCALAPPDATA")):
            if base and (Path(base) / "Google/Chrome/Application/chrome.exe").exists():
                return str(Path(base) / "Google/Chrome/Application/chrome.exe")
        for c in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome"):
            if Path(c).exists():
                return c
        self._context()   # starts Playwright; falls back to its own Chromium
        return self._pw.chromium.executable_path

    def _google_login(self):
        """Sign in to Google once, so sites with "Sign in with Google" just work. Google refuses sign-in inside a
        browser the bot controls ("This browser or app may not be secure"), so this opens a NORMAL Chrome window
        on the bot's own profile. You type your password there; the bot never sees it."""
        import subprocess
        self.busy = "Waiting for you to sign in to Google (in a Chrome window on the laptop)"
        if google_signed_in(self._context()):
            self.log("Google: the bot's browser is already signed in to Google ✓")
            return
        exe = self._chrome_exe()
        self._restart_browser(visible=False)   # free the profile for the normal window
        self.log("Google: a Chrome window is opening ON THE LAPTOP. Sign in to your Google account there, "
                 "then CLOSE that window (waiting up to 15 min).")
        kw = {}
        if os.name == "nt":   # make sure it shows even when the app runs hidden in the background
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 1
            kw["startupinfo"] = si
        try:
            proc = subprocess.Popen([exe, f"--user-data-dir={PROFILE_DIR}", "--no-first-run",
                                     "--no-default-browser-check", "--new-window", "https://accounts.google.com/"], **kw)
            try:
                proc.wait(timeout=900)
            except subprocess.TimeoutExpired:
                self.log("Google: still open after 15 minutes — closing it.")
                proc.terminate()
                proc.wait(timeout=30)
            time.sleep(2)   # let Chrome finish writing the profile
        except OSError as e:
            self.log(f"Google: couldn't open Chrome ({e}) — trying the bot's own window instead.")
            self._restart_browser(visible=True)
            page = self._page()
            page.goto("https://accounts.google.com/", wait_until="domcontentloaded")
            wait_for_human(page, lambda: google_signed_in(page.context), self.log,
                           "Sign in to Google in the window that just opened", timeout=600)
            self._restart_browser(visible=False)
        ok = google_signed_in(self._context())
        self.log("Google: signed in ✓ — sites offering “Sign in with Google” will use it." if ok else
                 "Google: not signed in (the window was closed before signing in?). Press “Sign in to Google” "
                 "to try again; meanwhile the bot uses email sign-ups.")

    def _pass_check(self, url):
        """SEEK sometimes shows "Just a moment… we need to check your connection" instead of the job.
        It usually clears by itself; if not, a window opens so you can tick the box yourself."""
        def load(pg):
            try:
                pg.goto(url, wait_until="domcontentloaded", timeout=60000)
            except Exception:
                pass
        page = self._page()
        load(page)
        if not connection_check(page):
            return True
        self.log("  the site is checking the connection (“Just a moment…”) — waiting for it to clear…")
        for _ in range(15):
            page.wait_for_timeout(2000)
            if not connection_check(page):
                return True
        was_hidden = not self._visible
        if was_hidden:
            self.log("  it didn't clear by itself — opening a Chrome window. Tick the box there if it asks.")
            self._restart_browser(visible=True)
            page = self._page()
            load(page)
        ok = wait_for_human(page, lambda: not connection_check(page), self.log,
                            "The site wants to check you're a person", timeout=300)
        if was_hidden:
            if ok:
                # SEEK only blocks the hidden browser, so keep a real (minimized) window for the rest of this run
                self._windowed = True
                self.log("  the site blocks the hidden browser — using a minimized Chrome window from now on.")
            self._restart_browser(visible=False)
        return ok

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
                    self._apply(kw["job_id"], submit_now=kw.get("submit_now", False))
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
                elif kind == "replay":
                    self.busy = "Re-testing saved failures"
                    rctx = self._pdf_browser().new_context(java_script_enabled=False)   # offline, scripts off
                    try:
                        learner.replay(rctx, store.get_profile(), log=self.log)
                    finally:
                        rctx.close()
                elif kind == "open_link":
                    self._open_verification(kw["job_id"], kw["link"])
                elif kind == "learn_style":
                    learner.propose_style_rules(log=self.log)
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
        total = dropped = 0
        for portal in ("seek", "linkedin"):
            if not s["portals"].get(portal):
                continue
            self.busy = f"Searching {portal}"
            if not self._ensure_login(portal):
                self.log(f"Skipping {portal}: not signed in.")
                continue
            # "graduate tester, junior qa test" = one search per phrase, not one search for all the words
            phrases = [k.strip() for k in s["keywords"].split(",") if k.strip()]
            signed_out = False
            for loc in locations:
                if signed_out:
                    break
                for kw in phrases:
                    page = self._page()
                    try:
                        if portal == "seek":
                            jobs = seek.search(page, kw, loc, int(s["pages_per_search"]), self.log)
                        else:
                            jobs = linkedin.search(page, kw, loc, int(s["pages_per_search"]),
                                                   s["easy_apply_only"], self.log)
                    except linkedin.SignedOut as e:
                        self.logged_in["linkedin"] = False
                        signed_out = True
                        self.log(f"⚠ LinkedIn signed the bot out ({e}). Skipping LinkedIn this run. "
                                 "Fix: Accounts tab → LinkedIn → Sign in now (on the laptop).")
                        orch.event("-", "linkedin", "signed_out", str(e))
                        break
                    except Exception as e:
                        self.log(f"✖ {portal} search for '{kw}' in '{loc}' failed: "
                                 f"{str(e).splitlines()[0][:160]} — moving on.")
                        continue
                    kept = [j for j in jobs if jobfilter.check(j.get("title"), s["keywords"])[0]]
                    dropped += len(jobs) - len(kept)
                    total += store.upsert_jobs(kept)
        self.log(f"Search finished — {total} new jobs added"
                 + (f" ({dropped} left out: wrong level or field for '{s['keywords']}')." if dropped else "."))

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
        host = job.get("site_host") or orch.host_of(job["url"])
        until = orch.site_paused(host)
        if until:
            msg = f"{host} is paused until {until.replace('T', ' ')[:16]} after repeated failures or a bot check."
            self.log("  " + msg)
            store.update_job(job_id, status="blocked", unanswered=[msg])
            orch.event(job_id, "orchestrator", "blocked", msg)
            return
        # when you asked to send it, mark it "submitting" so a crash mid-way never sends it twice
        store.update_job(job_id, status="submitting" if submit_now else "applying")
        orch.event(job_id, "orchestrator", "applying", autopilot=job.get("autopilot"))
        if not self._ensure_login(job["portal"]):
            store.update_job(job_id, status="error", note="Not signed in")
            return
        if not self._pass_check(job["url"]):
            store.update_job(job_id, status="error", unanswered=[
                "The site showed a “checking your connection” page that didn't clear — press Try again"])
            return
        if not submit_now and not self._screen(job, s, profile):
            return
        job = next((j for j in store.get_jobs() if j["id"] == job_id), job)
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
                    store.update_job(job_id, standard_docs=str(e)[:300])
                    orch.event(job_id, "critic", "standard_docs", str(e)[:300])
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
        fill_log = []
        exc = None
        learner.CLICKS.clear()
        try:
            # always stop at the last page: only the Verifier (or you) decides to send
            status, unanswered, final_page = mod.apply(page, ctx, job, profile, submit_now,
                                                       self._capture(fill_log), background=background)
        except Exception as e:
            exc = e
            status, unanswered, final_page = "error", [f"{e.__class__.__name__}: {str(e)[:120]}"], page
        self.fill_logs[job_id] = fill_log
        clicks = list(learner.CLICKS)
        store.update_job(job_id, route=clicks)
        early_cls = orch.classify(status, unanswered, exc)
        if early_cls in (orch.SITE_CHANGED, orch.DATA_GAP, orch.BUG):   # keep the page to re-test fixes on later
            try:
                learner.save_snapshot(job, final_page, unanswered, fill_log, early_cls)
            except Exception:
                pass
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
        if GOOGLE_PASSWORD in unanswered and not self._google_asked:
            # Google wants your password for this site: switch to a real window so it can show you, then retry
            self._google_asked = True
            self._windowed = True
            self.log("  switching to a Chrome window so you can type your Google password when Google asks.")
            self._restart_browser(visible=False)
            store.update_job(job_id, status="queued")
            self.submit("apply", job_id=job_id)
            return
        if GOOGLE_NEEDED in unanswered and not self._google_asked:
            # The site offers "Sign in with Google" but the bot's browser isn't signed in to Google yet:
            # open a window for you to sign in once, then try this job again.
            self._google_asked = True
            self._google_login()
            if google_signed_in(self._context()):
                store.update_job(job_id, status="queued")
                self.submit("apply", job_id=job_id)
                return
        # ── Orchestrator: classify the outcome and apply that class's rule ──
        cls = orch.classify(status, unanswered, exc)
        try:
            site = orch.host_of(final_page.url) or host
        except Exception:
            site = host
        fields["site_host"] = site
        fields["error_class"] = cls
        tries = int(job.get("attempts") or 0)
        if cls == orch.BUG:
            where = orch.save_bug(job_id, exc, final_page)
            self.log(f"  ✖ bug in the bot ({exc.__class__.__name__}) — details saved in {where}")
        if cls in (orch.TRANSIENT, orch.BUG) and tries < (len(orch.RETRY_WAITS) if cls == orch.TRANSIENT else 1):
            wait = orch.RETRY_WAITS[tries]
            self.log(f"  temporary problem ({unanswered[0][:80] if unanswered else cls}) — trying again in {wait}s")
            store.update_job(job_id, status="queued", attempts=tries + 1, unanswered=[], error_class=cls,
                             note=f"retry {tries + 1} in {wait}s")
            orch.event(job_id, "orchestrator", "queued", f"retry after {cls}", error_class=cls)
            threading.Timer(wait, lambda: self.submit("apply", job_id=job_id, submit_now=submit_now)).start()
            return
        if cls == orch.BLOCKED:
            fields["status"] = status = "blocked"
        tripped = orch.record_site(site, ok=cls is None, error_class=cls)
        if tripped:
            self.log(f"  ⏸ pausing {site} until {tripped.replace('T', ' ')[:16]} so the bot doesn't get your account flagged")
        fields["attempts"] = 0 if cls in (None, orch.DATA_GAP, orch.CLOSED) else tries + 1
        if submit_now and status == "applied":
            verifier.record_approval(site)   # you asked for it to be sent
        if status == "applied":
            learner.record_route(site, clicks)

        store.update_job(job_id, **fields)
        self._tidy_tabs()
        orch.event(job_id, "orchestrator", status, "; ".join(unanswered[:3]), error_class=cls, site=site,
                   autopilot=job.get("autopilot"))
        if unanswered:
            self.log("  needs your answer: " + "; ".join(unanswered[:6]))
        self.log(f"   status: {status}")
        if status == "ready_for_review":
            self._verify(job_id, final_page, fill_log, site, auto=(bool(s.get("auto_submit")) or bool(s.get("autopilot")))
                         and not job.get("submit_uncertain"))

    def _tidy_tabs(self):
        """Close the tabs a job left behind (company sites, pop-ups) — keep one, plus forms waiting for your OK."""
        keep = set(self.review_pages.values())
        try:
            pages = self._ctx.pages if self._ctx is not None else []
        except Exception:
            return
        for pg in pages[1:]:
            if pg not in keep:
                try:
                    pg.close()
                except Exception:
                    pass

    def _verify(self, job_id, page, fill_log, site, auto):
        """Verifier: check the filled form; send it only if every check passes and the site is trusted."""
        job = next((j for j in store.get_jobs() if j["id"] == job_id), None) or {}
        self.busy = f"Checking: {job.get('title', '')}"
        v = verifier.check(page, job, fill_log, use_claude=auto, log=self.log)
        if auto and v["ok"] and not verifier.trusted(site):
            v["ok"] = False
            v["reasons"].append(f"New site for the bot ({site}): its first {verifier.PROBATION} applications wait for you "
                                f"({verifier.trust(site)} approved so far)")
        for r in v["reasons"]:
            self.log("  ✋ hold: " + r)
        if v["ok"] and not v["reasons"]:
            self.log("  ✓ all checks passed: " + "; ".join(v["passed"]))
        store.update_job(job_id, verify=v)
        orch.event(job_id, "verifier", "submit" if (auto and v["ok"]) else "hold", "; ".join(v["reasons"])[:300])
        if auto and v["ok"]:
            self._submit(job_id, auto=True)


    _FILL_RX = re.compile(r"^\s+(Claude answered: )?(?!company site|needs your|status|found |ticked|account|"
                          r"SEEK|LinkedIn)(.+?) -> (.+)$")

    def _capture(self, fill_log):
        """A log function that also keeps every "question -> answer" line for the Verifier."""
        def log(msg):
            m = self._FILL_RX.match(msg or "")
            if m:
                if m.group(2).startswith("uploaded "):   # "uploaded resume -> Resume/CV*"
                    fill_log.append({"field": m.group(3).strip(), "value": m.group(2)[9:].strip(), "source": "upload"})
                else:
                    fill_log.append({"field": m.group(2).strip(), "value": m.group(3).strip(),
                                     "source": "claude" if m.group(1) else "rules"})
            self.log(msg)
        return log

    def _submit(self, job_id, auto=False):
        """Press Submit on the filled-in form: you pressed Submit on the website (auto=False),
        or the Verifier approved it in Autopilot (auto=True)."""
        job = next((j for j in store.get_jobs() if j["id"] == job_id), None)
        if not job:
            return
        mod = MODULES.get(job["portal"], direct)
        page = self.review_pages.pop(job_id, None)
        ok = False
        if page is not None:
            self.busy = f"Submitting: {job['title']}"
            store.update_job(job_id, status="submitting")   # if the app dies now, it won't send again blindly
            orch.event(job_id, "submitter", "submitting")
            try:
                ok = submit_external(page, self.log) if job.get("company_site") else mod.submit(page, self.log)
            except Exception as e:
                self.log(f"  submit failed: {e}")
                # pressed or not? can't tell, so don't send it a second time without you
                store.update_job(job_id, status="needs_input", submit_uncertain=True, unanswered=[
                    f"Sending failed part-way ({e.__class__.__name__}). Check the site or your email before trying again."])
                orch.event(job_id, "submitter", "needs_input", f"submit error {e.__class__.__name__}")
                return
            if not ok:
                self.review_pages[job_id] = page   # keep the filled form for you
                store.update_job(job_id, status="ready_for_review")
                orch.event(job_id, "submitter", "ready_for_review", "Submit button not found")
        if ok:
            proof = "unconfirmed"
            try:
                body = page.locator("body").inner_text()[:20000]
                if common._DONE.search(body) or applied_date(page):
                    proof = "confirmation_page"
            except Exception:
                pass
            store.update_job(job_id, status="applied", applied_on=date.today().isoformat(), unanswered=[],
                             submit_proof=proof, submit_uncertain=False, auto_submitted=auto)
            orch.event(job_id, "submitter", "applied", proof=proof, auto=auto, autopilot=job.get("autopilot"))
            learner.record_route(job.get("site_host") or orch.host_of(job.get("url")), job.get("route") or [])
            if not auto:
                verifier.record_approval(job.get("site_host") or orch.host_of(job.get("url")))
            try:
                page.close()
            except Exception:
                pass
            return
        if auto:
            return   # never re-fill and send by itself; it stays ready for you
        # The filled-in form is gone (app restarted etc.) – fill it again and submit straight away.
        self.log("  re-filling the form and submitting…")
        self._apply(job_id, submit_now=True)


    def _finish_visible(self, job_id):
        """Open a visible Chrome window, fill the application again and stop where you need to take over."""
        job = next((j for j in store.get_jobs() if j["id"] == job_id), None)
        if not job:
            return
        self.busy = f"Opening {job['title']} for you"
        verifier.reset_trust(job.get("site_host") or orch.host_of(job.get("url")), "you finished an application yourself")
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
            before, common.WINDOW = common.WINDOW, "visible"  # you're at the window, so Google can ask you directly
            try:
                status, unanswered, _ = mod.apply(page, vctx, job, profile, False, self.log, background=False)
            finally:
                common.WINDOW = before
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

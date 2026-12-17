# Job Auto-Apply (SEEK + LinkedIn)

A small website that runs on your own computer. It finds jobs on SEEK and LinkedIn in the locations you choose. Click **Apply** and a bot fills in the application with your saved details.

## Start it (Windows)
1. Double-click `run_jobbot.bat`.
2. The first time, Notepad opens `.env`. Type your SEEK and LinkedIn email and password, then save and close Notepad.
3. Your browser opens http://localhost:5055.

## Use it
- **My details**: your name, contact details, resume file path, cover letter and standard answers. Use the extra-questions section to set answers for any other questions.
- **Search & location**: your keywords, the places you want to work, which sites to search, and auto-submit on or off.
- **Jobs**: click **Find jobs**, then **Apply** on one job (or tick several and click **Apply to selected**).

The bot opens a real Chrome window. If a site asks for a code or a captcha, do it in that window and the bot carries on.

| Job type | What the bot does |
|---|---|
| SEEK Quick Apply | Fills every step. Submits if auto-submit is on, otherwise stops on the final page for you to submit |
| LinkedIn Easy Apply | Same as SEEK Quick Apply |
| "Apply on company site" | Opens the company page and fills what it can. **You** press Submit |

If the bot can't answer a question, the job is marked **Needs your input** and the question is shown. Add an answer under **My details → Extra questions** and the bot uses it from then on.

## Tailored CV and cover letter for every job
When **Search & location → "Write a new CV and cover letter for every job"** is on, the bot does this before each application:
1. It reads the job ad.
2. Claude rewrites your CV and writes a cover letter for that job, using **only facts from your real CV**: the resume file plus the CV text you paste in "My details".
3. A check catches stock AI phrases ("passionate", "proven track record", em dashes and so on). If any slipped in, the bot rewrites the text so it sounds like a person wrote it.
4. Both are saved as PDFs in `data/applications/<job>/` and uploaded with the application.

Click **View CV & letter** on a job to read them, see notes on how well you match, edit the letter, or ask for a fresh version.
This needs `ANTHROPIC_API_KEY` in `.env` (from console.anthropic.com). Each job costs a few cents.


How each CV is checked before it's used (up to 3 drafts):
- **True:** every employer, title, date, skill and number must be in your real CV, or the standard CV is sent instead.
- **Matches the ad:** the writer lists what the ad asks for and where your CV shows it; anything you have that the
  draft doesn't make visible (in the ad's own words) is sent back. The review window shows "the CV shows 7 of 8…".
- **Sounds like you:** no stock phrases, no "Spearheaded… resulting in…" bullets all the same shape and length,
  no soft-skill lists, Australian/NZ spelling. Your real CV is the style guide.
- **Learns from rejections:** each decline email adds lessons for that kind of role; CVs not sent yet are rewritten
  with them (never ones you edited yourself).

## Notes
- `.env` and `data/` are on your computer only. They are git-ignored.
- LinkedIn's rules forbid automated tools, and too many bot applications can get your account restricted. Keep the daily limit modest (default 25).
- Job sites change their pages often. If a step stops working, the bot leaves that tab open so you can finish it by hand.

## Apply to any job link
Paste a link to any job ad or application page (a company careers site, Workday, Greenhouse, Lever, PageUp, …) into the box on the Jobs tab and press **Apply to this link**. No SEEK/LinkedIn sign-in is needed: the bot opens the page, clicks Apply (on Workday: *Apply Manually*), signs in or creates an account with your SEEK email/password (or COMPANY_SITES_* in .env), fills the form, uploads your CV and stops for you to review and submit.

## Use it from your phone

1. In `.env` set `PHONE_ACCESS=yes` and `APP_PASSWORD=` a password of 8+ characters (not your SEEK one). Save, then restart the app.
2. If Windows asks whether Python may use networks, tick **Private** only (not Public).
3. The black window (and the Accounts tab) shows the address to open on your phone, e.g. `http://192.168.1.20:5055`. Sign in with the app password.

- **Same Wi-Fi:** the `http://192.168…` address works on your home Wi-Fi only.
- **Any network (4G/5G, work, anywhere):** double-click **setup_anywhere_link.bat**. It walks you through installing
  Tailscale on the laptop (free; nothing to install on the phone) and turns on Tailscale Funnel, which gives a fixed
  `https://<your-laptop>.<name>.ts.net` link. Anyone with the link reaches the sign-in page, so it needs an
  `APP_PASSWORD` of 12+ characters. To switch it off: **remove_anywhere_link.bat**. If the password is ever removed,
  the app refuses everything that comes in through the link.
- The laptop has to stay on, awake and running the app (Settings → Power → Sleep: Never while plugged in).
- 8 wrong passwords from one place lock sign-in there for 15 minutes. Changing `APP_PASSWORD` signs out every device.

## Keep it running by itself

Double-click **install_autostart.bat** once (after run_jobbot.bat has worked once). From then on the app starts
hidden every time you log in to Windows and restarts itself if it stops, so you can just open it on your phone.
It also offers to keep the laptop awake while plugged in (lid closed too). Turn on **Autopilot** in Settings
if you want it to apply on its own schedule.

- To stop it and turn this off: double-click **uninstall_autostart.bat**.
- After the laptop restarts, log in to Windows once; it starts then.
- Background log: `data/service.log`.

## Always-on link (works with the laptop off) — optional

A small copy of the app on a cheap server keeps your link working when the laptop is off. Do things there any
time; the laptop does them when it's on and sends back its latest data. Passwords, your sign-ins and CV files stay
on the laptop. Setup: [docs/always-on-link.md](docs/always-on-link.md).

## The agents (see docs/multi-agent-design.md)
- **Orchestrator**: retries temporary errors, pauses a site for 24 h after 3 failures or a robot check, never sends an application twice, logs everything to data/events.jsonl.
- **Screener**: skips clear mismatches (shown as “Not a fit” with an Apply anyway button), asks when a hard requirement depends on a fact it doesn't know.
- **Writing Critic**: every employer, title, date, qualification and number in a tailored CV must be in your real CV; otherwise your standard CV is used.
- **Verifier**: reads the filled form back before sending; auto-submits only when every check passes and you've approved 2 applications on that site.
- **Autopilot** (Search & location tab): searches and applies at set times with 2–6 minute gaps; switches itself off if too much fails.
- **Inbox** (Accounts tab → Email, optional): reads application emails read-only, marks jobs confirmed / declined / interview, opens account-confirmation links, and learns from declines.
- **Learner** (Stats tab): remembers what worked on each site, saves pages where applications stopped and re-tests them offline, suggests answers and writing rules for you to approve.

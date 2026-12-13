# EasyApply: multi-agent design

How the app should work as a team of agents that finds jobs, writes the documents, applies and checks
its own work, with you out of the loop for everything it can do honestly.

This design is built on the code that already exists (`bot/seek.py`, `bot/linkedin.py`, `bot/direct.py`,
`bot/common.py`, `bot/formfill.py`, `bot/answerer.py`, `bot/tailor.py`, `bot/worker.py`, `bot/store.py`).
Each agent below says which of those files it grows out of.

---

## 1. What "without me touching it" can and can't mean

A system that promises "no mistakes and no human, ever" would be lying. The honest goal is:

1. **The common path needs no touches.** Search, screen, write, fill, check, submit and confirm all run alone.
2. **The system never guesses to avoid asking you.** A wrong answer on an application is worse than a late
   one. When a fact is missing, it asks once, remembers the answer for good, and never asks that again.
3. **Every application is checked by a separate agent before it is sent.** If the check isn't sure, the
   application waits for you instead of going out.
4. **Your questions arrive in one batch**, not as interruptions: one "Questions" list you clear in a minute.

Things that will always need you, by design:

| Situation | Why the system won't do it alone |
|---|---|
| CAPTCHA / "are you a robot" checks | Getting past them is bypassing a site's security. The job is parked and you're told. |
| A fact that isn't in your CV or details (clearance, licence, a past manager's name) | Inventing it would be false information on an application. Asked once, then remembered. |
| Personal identity questions (gender, ethnicity, disability, date of birth) | Answered only from what you've stated yourself, never inferred. You set these once. |
| Legal declarations that change per job (criminal history detail, conflict of interest) | Must be your own statement. |
| Email verification links | Automatic **only if** you connect your inbox (Inbox agent, section 3.9). Otherwise you click the link. |

One more honest point: SEEK's and LinkedIn's terms don't allow automated applying, and either can restrict
an account they think is a bot. The design keeps volume and speed human-like (section 5.4), but it can't
make that risk zero.

---

## 2. The big picture

```mermaid
flowchart LR
    U[You: details, CV, links, answers] --> O
    O{{Orchestrator<br/>state machine}}
    O --> S1[1 Scout] --> S2[2 Screener] --> S3[3 Writer] --> S4[4 Writing Critic]
    S4 --> S5[5 Navigator] <--> S6[6 Form Filler]
    S5 --> S7[7 Verifier] --> S8[8 Submitter]
    S8 --> S9[9 Inbox agent]
    S9 --> L[10 Learner]
    S2 & S5 & S7 & S8 -. problems .-> O
    O -. questions it can't answer .-> Q[(Questions list)] --> U
    L --> M[(Memory: facts, answers,<br/>site playbooks, outcomes)]
    M --> S2 & S3 & S5 & S6 & S7
```

- **The Orchestrator is ordinary code, not an AI.** It's the one place that decides what runs next, retries,
  enforces limits and records state. Keeping it deterministic means a confused AI step can never skip the
  checks, double-submit or go over your daily limit.
- **Agents never call each other directly.** Each one reads a job record, does one thing and writes its result
  back. The Orchestrator moves the job to the next state. That makes every step restartable after a crash.
- **AI is used only where judgement is needed**: screening, writing, answering questions, finding the next
  button on an unknown page, and the final check. Everything else (clicking known buttons, filling known
  fields, retries) is plain code, which is faster, cheaper and predictable.

### Job states

```
found → screened ─┬→ skipped (with reason)
                  ├→ needs_you (a fact is missing)       ──you answer──┐
                  └→ writing → written → filling ─┬→ verifying ─┬→ submitting → submitted → confirmed
                                                  │             └→ held_for_review (Verifier unsure)
                                                  ├→ needs_you (question on the form) ──you answer──┘ (back to filling)
                                                  ├→ blocked (CAPTCHA / bot wall / site down)
                                                  └→ error (retry, then park)
```

Every move is written to `data/events.jsonl` (one line per event: time, job, agent, from-state, to-state,
reason). That log is what the Learner learns from and what you can read when something looks odd.

---

## 3. The agents

Each agent is described the same way: **what it receives**, **what it decides**, **what it passes on**, and
**what happens when it fails**.

### 3.0 Orchestrator (supervisor): grows out of `bot/worker.py`

| | |
|---|---|
| Receives | Every job record and every agent's result; your settings (daily limit, autopilot on/off, locations). |
| Decides | Which job and which agent run next; whether to retry, park or give up; whether limits allow another application today. |
| Passes on | One task to one agent: `{job_id, agent, attempt, deadline}`. |
| On failure | Classifies the error (section 4) and applies that class's rule. Never lets a job sit in a running state forever: any task past its deadline is marked failed and handled like an error. |

Rules it enforces that no AI step can override:
- Daily application limit (`max_per_day`) and a minimum gap between submissions (section 5.4).
- **At most one submission per job, ever.** Before the Submitter runs, the job is marked `submitting`. If the app
  crashes after that, the job is never re-submitted blindly: the Submitter first looks for proof it already went
  through (confirmation page, "You applied on…", confirmation email).
- Claude spend cap per job and per day; when hit, the remaining work waits until tomorrow.
- A per-site circuit breaker (section 4.3).

### 3.1 Scout (finds jobs): `bot/seek.py`, `bot/linkedin.py`, `bot/direct.py`

| | |
|---|---|
| Receives | Keywords, locations, portals from Settings; links you paste. |
| Decides | Nothing subjective. It collects jobs and removes duplicates, including the same job on SEEK and LinkedIn (same company + similar title + same city). |
| Passes on | A **JobCard**: `{id, portal, url, title, company, location, salary, posted, easy_apply, description_text}`. |
| On failure | Search page changed or timed out: retry with backoff, then skip that search for this run and log it. One failed search never stops the others (this already works per location). |

### 3.2 Screener (should I apply?): new, uses Claude

| | |
|---|---|
| Receives | JobCard + your **Fact Store** (section 6) + your preferences (location, salary floor, work type, deal-breakers). |
| Decides | `apply`, `skip` or `ask`, with a fit score (0–100) and the reasons. Hard rules run first in code (wrong city, below salary floor, already applied, expired ad). Claude judges the rest: required clearances, licences, citizenship, seniority, must-have skills. |
| Passes on | `{decision, fit_score, reasons[], must_haves[], missing_facts[]}`. `must_haves` goes to the Writer; `missing_facts` becomes questions for you. |
| On failure | If Claude is unavailable, only the hard rules run and the job goes to `apply` only if you've switched on "apply without screening". Otherwise it waits. |

Why it matters: applying to jobs you clearly can't get (for example "NV1 clearance required" when you have
none) wastes your daily limit and your reputation with recruiters.

Decision rule: `skip` only for clear mismatches, with the reason shown. Borderline jobs are applied to. A
must-have that depends on a fact the system doesn't know (for example "Do you hold a current Working With
Children Check?") becomes `ask`, never a guess.

### 3.3 Writer (tailored CV and cover letter): `bot/tailor.py`

| | |
|---|---|
| Receives | JobCard, `must_haves`, your master CV, Fact Store, writing feedback memory (your past edits). |
| Decides | What to emphasise and in what order; which true achievements match this job. |
| Passes on | `{cv_json, letter_text, claims[]}`. Each claim is a statement paired with the CV line it comes from. |
| On failure | Claude error: retry once, then fall back to your standard CV and letter, and mark the job "standard documents" so you can see it. |

### 3.4 Writing Critic (checks the documents): new; it grows out of the humaniser pass in `tailor.py`

| | |
|---|---|
| Receives | Writer output, master CV, job ad. |
| Decides | Pass or fail on three checks: **(1) Truth:** every claim traces to a line of your CV or Fact Store, so a new number, employer, tool or qualification is a fail. **(2) Fit:** the ad's must-haves the CV can honestly cover are covered. **(3) Voice:** no stock phrases or em dashes, reads like a person. |
| Passes on | Approved PDFs, or a fail list sent back to the Writer. |
| On failure | Two rewrites at most. Still failing on **truth**: use your standard CV and letter, never the bad version. Still failing only on voice: use it and note it. |

The truth check is done by code where it can be (new numbers, dates, employer names not in the CV are
detected by plain text comparison), with Claude for the rest. A different prompt from the Writer's is used,
so the same blind spot doesn't approve its own mistake.

### 3.5 Navigator (drives the browser): `bot/common.py` (`apply_external`, `click_apply_button`, `handle_account`) and the portal `apply()` functions

| | |
|---|---|
| Receives | The job URL, the site playbook for that host from memory (if any), your logins from `.env`. |
| Decides | Which page it is on (job ad / sign-in chooser / create account / form step / review / done / blocked) and what moves it forward: Apply, Apply Manually, sign in or create account, Next, accept required consent. Order: **site playbook → built-in rules → Claude picks a button** (`answerer.next_step`). |
| Passes on | Each form page to the Form Filler; the final review page to the Verifier; the steps it took to the Learner. |
| On failure | See section 4. A page it has seen 3 times without progress = stuck: it stops and parks the job with a screenshot, never loops forever. |

It never presses a final Submit itself. Only the Submitter does, and only after the Verifier says yes.

### 3.6 Form Filler / Answerer: `bot/formfill.py`, `bot/answerer.py`

| | |
|---|---|
| Receives | The fields on the current page (label, type, options, required), your details, Fact Store, answer memory, job ad, tailored files. |
| Decides | The answer for each field, in this order: **(1) your saved answers** → **(2) built-in rules** (`RULES`) → **(3) answer memory** (what you answered for the same question before) → **(4) Claude**, which must reply `known=false` when the honest answer needs a fact it doesn't have. |
| Passes on | Filled page back to the Navigator, plus `{field, value, source, confidence}` for every field (source = saved / rule / memory / Claude). Unanswerable required fields become questions for you. |
| On failure | Value didn't stick (dropdown didn't select, date format refused): try the next method (type, pick from list, keyboard), then report it unanswered. Never leaves a wrong value in place: it clears the field instead. |

Uploads: CV to CV inputs, letter to letter inputs, never to photo inputs (already in place).

### 3.7 Verifier (the final check before sending): new, the most important safety step

| | |
|---|---|
| Receives | The filled review page (DOM text + full-page screenshot), the Filler's field list, your Fact Store, the job. |
| Decides | `submit` or `hold`. |
| Passes on | `submit` → Submitter. `hold` → state `held_for_review` with the exact reasons, shown on the Jobs tab with the screenshot. |
| On failure | If it can't read the page or Claude is down: `hold`. The default is always the safe side. |

Checks, in this order (code first, Claude last):
1. **Right job:** the job title/company on the form matches the job (this partly exists as `shows_job_title`).
2. **Read back every value from the page**, not from memory of what was typed, and compare it with what the
   Filler meant to put there. Catches dropdowns that silently picked the wrong option.
3. **Every value traces to a source**: your details, saved answers, Fact Store or an approved document. A value
   with no source → hold.
4. **Required fields** all filled; **files** attached are this job's CV/letter, not a previous job's.
5. **Consent boxes:** required ones ticked, marketing ones unticked.
6. **Claude review** of the whole page for anything odd (an answer that contradicts another, a free-text answer
   about the wrong company). Claude can only make it hold, never override a failed code check.
7. **Confidence gate:** in Autopilot, auto-submit only if every check passed **and** the site is out of probation
   (section 5.3). Otherwise hold.

### 3.8 Submitter + Confirmer: `submit()` in `seek.py`, `linkedin.py`, `direct.py`, `common.submit_external`

| | |
|---|---|
| Receives | A job the Verifier approved, on the same open page. |
| Decides | Whether submission succeeded: confirmation text on the page, "You applied on…", or (via the Inbox agent) a confirmation email. |
| Passes on | `submitted` (with proof) or `unconfirmed`. |
| On failure | Page changed after Submit with no confirmation: **don't press again**. Mark `unconfirmed` and let the Inbox agent / a later check of the job page settle it. If it's still unclear after 24 h, the job is shown to you. |

### 3.9 Inbox agent (optional; needs your permission): `bot/inbox.py`

Only if you connect an email inbox (Gmail with an app password, or any IMAP mailbox; the login lives in `.env`
as `EMAIL_ADDRESS` / `EMAIL_APP_PASSWORD`). It opens the mailbox read-only and fetches with `BODY.PEEK`, so
nothing is marked read, moved, deleted or sent. It checks every 2 hours, or when you press **Check email now**.

| | |
|---|---|
| Receives | New emails that look like they're about applications: from SEEK, LinkedIn, application systems (Workday, Greenhouse, PageUp…), or a company you applied to, or with an application-type subject. Everything else is skipped unread. |
| Decides | What each email is (received, viewed, declined, interview, assessment, offer, verification, other; Claude when available, simple rules otherwise) and which job it's about (company must match; the title decides between several). |
| Passes on | Received/viewed → job confirmed. Interview/assessment/offer → outcome recorded and a banner on the Jobs tab. Verification → the link is opened **only if it's on that job's own website**, then the job is retried. **Declined → outcome recorded and handed to the Learner (3.10) to learn from.** |
| On failure | Login refused → clear message on the Accounts tab (Gmail needs an app password). Can't classify or match → listed as "no matching job" and left alone. It never replies to, deletes or sends any email. |

**Learning from declines.** Most rejection emails give no reason, so lessons are treated as likely explanations,
not facts. For each decline, Claude compares the job ad, the CV that was sent and your real CV, and returns:
- *CV lessons*: things your real CV shows that the sent CV under-sold, for similar roles (e.g. "for QA roles, put
  the Playwright regression suite in the summary"). These go into the CV writer's prompt for future jobs, and the
  Writing Critic's truth check still applies, so a lesson can never add something your CV doesn't show.
- *Skill gaps*: requirements you don't meet. Shown to you on the Stats tab and given to the Screener; **never added
  to a CV.**
Repeated lessons are counted, so patterns across several declines stand out.

Without this agent, a site that wants email verification puts the job in `needs_you` with "click the link we
sent you, then press Continue".

### 3.10 Learner (gets better over time): new

| | |
|---|---|
| Receives | `events.jsonl`, the Filler's field logs, Verifier holds, your answers to questions, your edits to documents, outcomes from the Inbox agent. |
| Decides | What to remember and what to propose (section 6). |
| Passes on | Updates to memory (automatic for safe kinds), and proposed changes for you to approve (for unsafe kinds). |
| On failure | Learning is never on the critical path: if it fails, applying carries on with the existing memory. |

---

## 4. Error handling

### 4.1 Every error gets a class, and each class has one rule

| Class | Examples | Rule |
|---|---|---|
| **Transient** | timeout, "navigation interrupted", network blip, page still loading | Retry up to 3 times with growing waits (5 s, 30 s, 2 min). Then treat as Site-changed. |
| **Site changed / unknown page** | expected button missing, new form layout | Navigator falls back to Claude picking the next step; the result is recorded for the Learner. Stuck after that: park with screenshot (`needs_you`, "Finish it myself"). |
| **Data gap** | required question with no known honest answer | Ask you once (Questions list). Your answer goes to answer memory and is reused everywhere after. |
| **Auth** | wrong password, account exists, email verification | Try sign-in, then create account (exists today). Verification → Inbox agent, else ask. Wrong password for a site → that site's jobs paused, you're told once. |
| **Blocked** | CAPTCHA, "unusual activity", rate limit, 403 | Never bypassed. Stop that site (circuit breaker), park the job, tell you. |
| **Closed** | job expired, "no longer accepting" | `skipped` with reason (exists today). |
| **Bug** | Python exception inside our code | Save stack trace + page snapshot to `data/errors/`; job → `error`; one automatic retry; then parked. The Learner groups repeats so one fix clears them all. |
| **AI unavailable** | Claude 401 / out of credit / overloaded | 401: stop using Claude and tell you once (exists today). Overloaded: wait and retry. Steps that need Claude to stay safe (Verifier, truth check) **hold** instead of skipping the check. |

### 4.2 Nothing is lost on a crash
Each job's state and every step's output are saved before the next step starts. On restart, the Orchestrator
resumes each job from its last saved state. The only step that is not simply re-run is `submitting`
(see 3.0 and 3.8).

### 4.3 Circuit breakers
- **Per site:** 3 failed applications in a row on the same host (for example one company's Workday) → that host is paused
  for 24 h and you're told. Prevents hammering a broken or blocking site and getting your account flagged.
- **Per portal login:** a SEEK or LinkedIn sign-in failure pauses that portal until you fix it.
- **Global:** more than 50 % of the last 10 applications failed → Autopilot turns itself off and tells you why.

---

## 5. Autopilot: how it runs without you

### 5.1 One-time setup (your only required touches)
1. Logins in `.env` (exists).
2. Your CV + "My details" (exists).
3. **Facts interview (new):** a short form the first time, covering work rights, licences, clearances, notice period,
   salary floor, willingness to relocate, and identity answers you choose to give or decline. It fills the Fact Store.
   Most "needs your input" today is one of these.

### 5.2 Daily loop (no touches)
On a schedule you set (for example 9 am and 2 pm): Scout → Screener → Writer → Critic → Navigator/Filler →
Verifier → Submitter → Inbox. At the end it writes a summary: applied, held for you, questions for you,
skipped with reasons.

### 5.3 Trust is earned per site (probation)
A site or form type the system hasn't applied through before starts in **probation**: the Verifier holds the
first 2 applications there for you to look at, even if every check passes. After 2 that you approve without
changes, that host auto-submits. If you change anything on a held application, probation restarts for that
host and the Learner records what you changed. This is how "no mistakes" is approached in practice: the
system proves itself on each site before it is trusted with it.

### 5.4 Pacing
Random 2–6 minute gaps between submissions, at most your daily limit, no applying between 11 pm and 7 am.
This keeps behaviour human-like on SEEK and LinkedIn.

---

## 6. How it improves itself

All memory lives in `data/` on your laptop, never in GitHub.

| Memory | What goes in | Who can write | Used by |
|---|---|---|---|
| **Fact Store** `facts.json` | True facts about you: licences, clearances, work rights, notice | **Only you** (facts interview, answers to questions). Never written by AI. | Screener, Critic, Filler, Verifier |
| **Answer memory** `answers.json` | Question → your answer, with the normalised question text ("previously worked for {company}?") | Automatic, from your answers only | Filler |
| **Site playbooks** `playbooks.json` | Per host / ATS (Workday, Greenhouse, PageUp…): the button sequence that worked, field quirks, whether accounts are needed | Automatic, after a **successful, confirmed** application | Navigator, Filler |
| **Writing feedback** `style.json` | Patterns in your edits to CVs and letters ("never say passionate", "lead with testing tools") | Automatic summary, shown to you | Writer, Critic |
| **Outcomes** `outcomes.json` | Which applications got interviews / rejections / silence | Inbox agent or you | Screener (fit calibration), Writer |

### 6.1 Safe vs unsafe learning
- **Learned automatically** (can only make the next run follow a path that already worked or reuse your own
  words): answer memory, playbooks from confirmed successes, style notes.
- **Never learned automatically:** new facts about you, new rules in `formfill.RULES`, changes to code, changes to
  the Verifier's checks. The Learner **proposes** these on an "Improvements" panel with the evidence (for example
  "Phone Device Type was asked 14 times, you always chose Mobile, so add a rule?") and you approve them.

### 6.2 Every proposed change is tested before it's used
Each failure is saved as a page snapshot (HTML + screenshot) in `data/replays/`. A **replay suite** (the same
fake-site technique used to test the Workday flow) re-runs the Filler and Navigator against every saved
snapshot. An improvement is only switched on if:
1. it fixes the snapshot it was made for, and
2. it doesn't break any snapshot that passed before.

This turns every real failure into a permanent test, so fixed mistakes stay fixed.

### 6.3 What gets measured (shown on a Stats tab)
- **Zero-touch rate:** applications that went out with no input from you. Goal: up week on week.
- Questions asked per application (should fall as answer memory grows).
- Verifier holds, and how many of those you changed (true catches) vs approved as-is (over-cautious).
- Failures per site and per class.
- Interview rate by fit score (tells whether the Screener's scores mean anything).

---

## 7. Data passed between agents (contracts)

Every agent reads and writes the job record in `data/jobs.json`. The parts each one adds:

```jsonc
{
  "id": "direct-575da866128a",
  "state": "verifying",
  "card":      { "portal": "direct", "url": "…", "title": "…", "company": "…", "location": "…", "description_text": "…" },
  "screen":    { "decision": "apply", "fit_score": 78, "reasons": ["…"], "must_haves": ["…"], "missing_facts": [] },
  "documents": { "cv": "data/docs/…/cv.pdf", "letter": "data/docs/…/letter.pdf", "critic": "pass", "standard_fallback": false },
  "fill":      [ { "field": "Phone Device Type", "value": "Mobile", "source": "rule", "page": 1 } ],
  "verify":    { "result": "hold", "reasons": ["probation: first application on rsmaus.wd105.myworkdayjobs.com"], "screenshot": "review.png" },
  "submit":    { "result": "submitted", "proof": "confirmation_page", "at": "2026-12-13T10:42" },
  "attempts":  { "navigator": 1, "verifier": 1 },
  "events":    "see data/events.jsonl"
}
```

---

## 8. What exists today vs what's new

| Agent | Today | To build |
|---|---|---|
| Orchestrator | `worker.py` queue, daily limit, retries in places | Explicit state machine, error classes, circuit breakers, events log, submitting-state guard |
| Scout | SEEK, LinkedIn, pasted links | Cross-portal duplicate check |
| Screener | Expired/applied checks only | Fit decision with Claude + Fact Store |
| Writer | `tailor.py` | `claims[]` with sources |
| Writing Critic | Cliché check + one rewrite | Truth check against the CV |
| Navigator | `apply_external`, accounts, Claude next step | Site playbooks, stuck detection by page fingerprint |
| Form Filler | Rules, saved answers, Claude answerer | Answer memory, per-field source log |
| Verifier | Job-title check before auto-submit | Full read-back check, probation |
| Submitter | Per-portal submit, confirmation text | Proof record, never-twice guard |
| Inbox agent | Built: `bot/inbox.py` | – |
| Learner | Built: `bot/learner.py`, Stats tab | – |

### Build status
All seven steps below are built and were tested against fake sites, a fake mailbox and a stand-in for Claude.
None has yet been tested on real SEEK, LinkedIn, Workday or a real inbox.

### Build order (each step is useful on its own)
1. **Orchestrator states + events log + error classes.** Everything else reports into it.
2. **Verifier with read-back and probation.** This is what makes auto-submit safe enough to switch on.
3. **Facts interview + answer memory.** Biggest drop in "needs your input".
4. **Screener.** Stops wasted applications.
5. **Critic truth check.**
6. **Site playbooks + replay suite + Learner proposals.**
7. **Inbox agent** (only if you want to connect your email).

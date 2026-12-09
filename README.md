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

## Notes
- `.env` and `data/` are on your computer only. They are git-ignored.
- LinkedIn's rules forbid automated tools, and too many bot applications can get your account restricted. Keep the daily limit modest (default 25).
- Job sites change their pages often. If a step stops working, the bot leaves that tab open so you can finish it by hand.

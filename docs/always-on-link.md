# The always-on link (for when the laptop is off)

The anywhere-link (Tailscale) only works while the laptop is on. The always-on link is a small copy of the app
on a rented server that never switches off:

```
phone ──> always-on link (server) <── laptop (does the actual applying when it's on)
```

- **Laptop off:** open the link, see your jobs, questions, emails news and stats as of the last time the laptop
  was on, and do anything: answer questions, paste job links, press Apply, change settings. It's all saved.
- **Laptop on:** every 20 seconds it picks up what you did and does it exactly as if you'd clicked it on the
  laptop, then sends its latest data back. A banner on the link says whether the laptop is on.
- **What stays on the laptop:** your `.env` (SEEK/LinkedIn/email passwords, Claude key), the bot's browser with
  your sign-ins, and the CV/letter PDF files. The server only gets the app's data (jobs, answers, your details,
  settings) and the text of tailored letters.
- Signing in, "I'm not a robot" checks and the actual applying still happen on the laptop.

Cost: about US$2–5 a month on Fly.io (it sleeps when nobody's using it). Any server that runs Docker works.

## Set it up (about 15 minutes, on the laptop)

1. **Make the shared secret.** In the easyapply folder, click the address bar, type `cmd`, press Enter, then run:
   ```
   python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
   Copy the long line it prints. That's your `RELAY_TOKEN`. Keep it private.
2. **Pick a password for the link** (12+ characters). It can be the same as your `APP_PASSWORD`.
3. **Make a Fly.io account** at fly.io (it asks for a card) and install its tool. In PowerShell:
   ```
   iwr https://fly.io/install.ps1 -useb | iex
   fly auth login
   ```
4. **Open `fly.toml`** in Notepad and change `CHANGE-ME-jobbot-link` to a name of your own,
   e.g. `my-jobs-7421`. Save.
5. **Create and start the server** (in the easyapply folder):
   ```
   fly launch --copy-config --no-deploy
   fly volumes create jobbot_data --size 1 --region syd
   fly secrets set APP_PASSWORD="your link password" RELAY_TOKEN="the long secret"
   fly deploy
   ```
   (If `fly launch` asks to change settings or add a database, say no.)
6. **Connect the laptop.** Add these to the laptop's `.env`, then restart the app:
   ```
   RELAY_URL=https://your-name.fly.dev
   RELAY_TOKEN=the same long secret
   ```
   The Accounts tab then says "✓ Synced with your always-on link".
7. **On your phone,** open `https://your-name.fly.dev`, sign in, and Add to Home Screen.

## Updating it later

After `git pull` on the laptop, run `fly deploy` again so the server has the same version.

## Turning it off

`fly apps destroy your-name` deletes the server and everything on it. Remove the two `RELAY_` lines from the
laptop's `.env`.

## Other servers

Any Linux server with Docker: `docker build -t jobbot-link .` then
`docker run -d --restart unless-stopped -p 8080:8080 -v jobbot_data:/app/data -e APP_PASSWORD=... -e RELAY_TOKEN=... jobbot-link`,
with an HTTPS proxy (e.g. Caddy) in front. Never run it over plain http on the internet.

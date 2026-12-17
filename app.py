"""Job Auto-Apply — local website.  Run:  python app.py   then open http://localhost:5055"""
import hashlib
import hmac
import os
import re
import secrets
import shutil
import socket
import subprocess
import time
import webbrowser
from datetime import date, timedelta
from pathlib import Path

from dotenv import load_dotenv
from flask import (Flask, abort, jsonify, redirect, render_template, render_template_string, request,
                   send_from_directory, session)

HERE = Path(__file__).resolve().parent
ENV = HERE / ".env"
_ON_SERVER = os.getenv("RELAY_MODE", "").strip().lower() in ("1", "yes", "true", "on")   # settings come from the host
if not ENV.exists() and not _ON_SERVER:
    if (HERE / ".env.example").exists():
        shutil.copy(HERE / ".env.example", ENV)
    else:
        ENV.write_text("SEEK_EMAIL=\nSEEK_PASSWORD=\nSEEK_DOMAIN=au.seek.com\nLINKEDIN_EMAIL=\nLINKEDIN_PASSWORD=\n"
                       "COMPANY_SITES_EMAIL=\nCOMPANY_SITES_PASSWORD=\nANTHROPIC_API_KEY=\n"
                       "EMAIL_ADDRESS=\nEMAIL_APP_PASSWORD=\nEMAIL_IMAP_HOST=\n"
                       "PHONE_ACCESS=no\nAPP_PASSWORD=\n", encoding="utf-8")
load_dotenv(ENV, override=not _ON_SERVER)

from bot import relay, store, tailor  # noqa: E402
from bot.worker import get_worker as _laptop_worker  # noqa: E402

app = Flask(__name__)


def get_worker():
    """The bot. On the always-on server there is none: a stand-in shows the laptop's last status."""
    return relay.Stand_in() if relay.RELAY_MODE else _laptop_worker()

# ── using the app from your phone ─────────────────────────────
# PHONE_ACCESS=yes in .env makes the app reachable from other devices (your phone on the same Wi-Fi, or
# anywhere through Tailscale). Then APP_PASSWORD (8+ characters) is required on every device, the laptop too.
PHONE_ACCESS = os.getenv("PHONE_ACCESS", "").strip().lower() in ("1", "yes", "true", "on")
APP_PASSWORD = os.getenv("APP_PASSWORD", "").strip()
if PHONE_ACCESS and len(APP_PASSWORD) < 8:
    print("\n⚠ PHONE_ACCESS is on but APP_PASSWORD in .env is missing or shorter than 8 characters.\n"
          "  The app stays on this computer only until you set a password.\n")
    PHONE_ACCESS = False
LOGIN_REQUIRED = PHONE_ACCESS
if relay.RELAY_MODE:
    # the always-on link is on the internet: it always needs a strong password, and the laptop's shared secret
    if len(APP_PASSWORD) < 12 or len(relay.RELAY_TOKEN) < 24:
        raise SystemExit("RELAY_MODE needs APP_PASSWORD (12+ characters) and RELAY_TOKEN (24+ characters).")
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)   # the host's HTTPS proxy
    PHONE_ACCESS = LOGIN_REQUIRED = True
    app.config.update(SESSION_COOKIE_SECURE=True, MAX_CONTENT_LENGTH=25 * 1024 * 1024)


def _secret_key():
    f = store.DATA / "secret_key"
    if not f.exists():
        f.write_text(secrets.token_hex(32), encoding="utf-8")
    return f.read_text(encoding="utf-8").strip()


app.secret_key = _secret_key()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
                  PERMANENT_SESSION_LIFETIME=timedelta(days=30))
_PW_TAG = hashlib.sha256(("jobbot|" + APP_PASSWORD).encode()).hexdigest()[:16]   # changing the password signs everyone out
_FAILS = {}   # ip -> [times of wrong passwords]

LOGIN_PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Job Auto-Apply — sign in</title><style>
body{margin:0;font:16px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:#f4f6fb;color:#1b2333;display:grid;place-items:center;min-height:100vh;padding:0 4vw;box-sizing:border-box}
form{box-sizing:border-box;background:#fff;border:1px solid #e4e7ee;border-radius:12px;padding:24px;width:min(92vw,360px);max-width:100%}
h1{font-size:20px;margin:0 0 16px} input{width:100%;box-sizing:border-box;padding:12px;font:inherit;border:1px solid #e4e7ee;border-radius:8px}
button{margin-top:12px;width:100%;padding:12px;border:0;border-radius:8px;background:#2f5bea;color:#fff;font:inherit;font-weight:600}
.err{color:#c0262d;margin:10px 0 0}</style></head><body>
<form method="post"><h1>Job Auto-Apply</h1>
<input type="password" name="password" placeholder="App password" autocomplete="current-password" autofocus required>
<button>Sign in</button>{% if err %}<p class="err">{{ err }}</p>{% endif %}</form></body></html>"""


@app.route("/login", methods=["GET", "POST"])
def login_page():
    if not LOGIN_REQUIRED:
        return redirect("/")
    err = ""
    if request.method == "POST":
        ip = _client_ip()
        now = time.time()
        recent = [t for t in _FAILS.get(ip, []) if now - t < 900]
        if len(recent) >= 8:
            err = "Too many wrong passwords. Wait 15 minutes."
        elif hmac.compare_digest((request.form.get("password") or "").encode(), APP_PASSWORD.encode()):
            _FAILS.pop(ip, None)
            session.clear()
            session.permanent = True
            session["ok"] = _PW_TAG
            return redirect("/")
        else:
            recent.append(now)
            time.sleep(1)   # slows down anyone guessing
            err = "Wrong password."
        _FAILS[ip] = recent
    return render_template_string(LOGIN_PAGE, err=err), (429 if err.startswith("Too many") else 200)


def _client_ip():
    """The visitor's address. Through the anywhere-link (Tailscale Funnel) every request arrives from this
    computer itself, so use the address Tailscale forwards; nobody outside can fake a local connection."""
    ip = request.remote_addr or "?"
    fwd = request.headers.get("X-Forwarded-For", "")
    if ip in ("127.0.0.1", "::1") and fwd:
        return fwd.split(",")[0].strip()
    return ip


@app.get("/logout")
def logout():
    session.clear()
    return redirect("/login")


def _via_link():
    """True for requests that came in through the anywhere-link rather than from this computer or the Wi-Fi."""
    host = (request.host or "").split(":")[0].lower()
    return bool(request.headers.get("X-Forwarded-For") or request.headers.get("Tailscale-Funnel-Request")
                or host.endswith(".ts.net"))


@app.before_request
def require_login():
    if request.headers.get("X-Internal") == relay.INTERNAL:
        return None   # the app doing one of your phone to-dos itself
    if request.path.startswith("/relay/"):
        return None   # laptop <-> server: checked with RELAY_TOKEN in those routes
    if not LOGIN_REQUIRED:
        # no password set: never let anyone in through the anywhere-link
        if _via_link():
            return "Phone access is off. Set PHONE_ACCESS=yes and APP_PASSWORD in .env on the laptop.", 403
        return None
    if request.endpoint in ("login_page", "logout"):
        return None
    if session.get("ok") == _PW_TAG:
        return None
    if request.path.startswith(("/api/", "/files/")):
        return jsonify(error="signed out"), 401
    return redirect("/login")


# ── the always-on link (see bot/relay.py) ──
@app.before_request
def relay_server():
    """On the server: keep each change you make as a to-do for the laptop, and show it straight away."""
    if not relay.RELAY_MODE or request.path.startswith("/relay/") or request.path == "/api/relay":
        return None
    if request.path.startswith("/files/"):
        return ("The CV and cover letter files stay on your laptop. Open them there, or read the letter in the "
                "review window."), 404
    if request.method == "GET" and request.path in ("/api/env", "/api/phone"):
        return jsonify(relay.meta()["cached"].get(request.path) or {})
    if request.method == "POST" and request.path.startswith("/api/"):
        if request.files:
            return jsonify(error="Upload files on the laptop."), 400
        if request.headers.get("X-Internal") != relay.INTERNAL:
            relay.record("POST", request.path, request.get_json(silent=True),
                         relay.device(request.headers.get("User-Agent")))
    return None


def _relay_body():
    raw = request.get_data()
    if request.headers.get("Content-Encoding") == "gzip":
        import gzip
        raw = gzip.decompress(raw)[:200 * 1024 * 1024]
    return __import__("json").loads(raw or b"{}")


def _replay(cmd):
    with app.test_client() as c:
        c.open(cmd["path"], method=cmd["method"], json=cmd.get("json"), headers={"X-Internal": relay.INTERNAL})


@app.get("/relay/commands")
def relay_commands():
    if not relay.RELAY_MODE or not relay.token_ok(request.headers.get("Authorization")):
        return jsonify(error="no"), 401
    return jsonify(items=relay.pending(int(request.args.get("after", 0) or 0)))


@app.post("/relay/ack")
def relay_ack():
    if not relay.RELAY_MODE or not relay.token_ok(request.headers.get("Authorization")):
        return jsonify(error="no"), 401
    relay.ack(int(_relay_body().get("upto") or 0))
    return jsonify(ok=True)


@app.post("/relay/snapshot")
def relay_snapshot():
    if not relay.RELAY_MODE or not relay.token_ok(request.headers.get("Authorization")):
        return jsonify(error="no"), 401
    return jsonify(ok=True, files=relay.receive(_relay_body(), _replay))


@app.get("/api/relay")
def relay_info():
    if relay.RELAY_MODE:
        return jsonify(relay.status())
    return jsonify(mode="laptop", configured=bool(relay.RELAY_URL), url=relay.RELAY_URL, **relay.LAPTOP)


_LINK = {"t": 0, "url": ""}


def _tailscale():
    exe = shutil.which("tailscale")
    if not exe:
        win = Path(os.getenv("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"
        exe = str(win) if win.exists() else None
    return exe


def anywhere_link(port):
    """The https link from setup_anywhere_link.bat (Tailscale Funnel), if it's on and points at this app."""
    if time.time() - _LINK["t"] < 30:
        return _LINK["url"]
    url = ""
    exe = _tailscale()
    if exe:
        try:
            out = subprocess.run([exe, "funnel", "status"], capture_output=True, text=True, timeout=5,
                                 creationflags=0x08000000 if os.name == "nt" else 0).stdout
            if f":{port}" in out:
                m = re.search(r"(https://\S+?)/?\s+\(Funnel on\)", out)
                url = m.group(1) if m else ""
        except (OSError, subprocess.SubprocessError):
            pass
    _LINK.update(t=time.time(), url=url)
    return url


def phone_addresses(port):
    """Addresses your phone can open: this computer on your Wi-Fi, and on Tailscale (100.x) if it's installed."""
    ips = set()
    try:
        s_ = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s_.connect(("10.255.255.255", 1))   # no packet is sent; it just picks the Wi-Fi/LAN address
        ips.add(s_.getsockname()[0])
        s_.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    out = []
    for ip in sorted(ips):
        if ip.startswith("127."):
            continue
        a, b = (int(x) for x in ip.split(".")[:2])
        kind = "Tailscale (works anywhere)" if a == 100 and 64 <= b <= 127 else "same Wi-Fi only"
        out.append({"url": f"http://{ip}:{port}", "kind": kind})
    return out


@app.get("/api/phone")
def phone_info():
    port = int(os.getenv("PORT", "5055"))
    return jsonify(enabled=PHONE_ACCESS, addresses=phone_addresses(port) if PHONE_ACCESS else [],
                   password_set=len(APP_PASSWORD) >= 8, strong_password=len(APP_PASSWORD) >= 12,
                   anywhere=anywhere_link(port) if PHONE_ACCESS else "", autostart=_autostart_on())


def _autostart_on():
    """True when install_autostart.bat has put the app in Windows start-up."""
    appdata = os.getenv("APPDATA")
    return bool(appdata) and (Path(appdata) / "Microsoft/Windows/Start Menu/Programs/Startup/Job Auto-Apply.vbs").exists()


@app.get("/")
def index():
    return render_template("index.html")


@app.route("/api/profile", methods=["GET", "POST"])
def profile():
    if request.method == "POST":
        return jsonify(store.save_profile(request.json or {}))
    return jsonify(store.get_profile())


@app.route("/api/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        return jsonify(store.save_settings(request.json or {}))
    return jsonify(store.get_settings())


@app.get("/api/env")
def env_status():
    load_dotenv(ENV, override=True)
    has = lambda k: bool(os.getenv(k, "").strip())
    return jsonify({
        "env_path": str(ENV),
        "seek": has("SEEK_EMAIL") and has("SEEK_PASSWORD"),
        "linkedin": has("LINKEDIN_EMAIL") and has("LINKEDIN_PASSWORD"),
        "claude": has("ANTHROPIC_API_KEY"),
        "email": has("EMAIL_ADDRESS") and has("EMAIL_APP_PASSWORD"),
    })


@app.get("/api/company_accounts")
def company_accounts():
    from bot.common import company_accounts as ca
    return jsonify(ca())


@app.post("/api/login/<portal>")
def login(portal):
    load_dotenv(ENV, override=True)
    w = get_worker()
    busy, waiting = w.busy, w.q.qsize()
    w.submit("login", portal=portal)
    return jsonify(ok=True, busy=busy or "", waiting=waiting)


@app.post("/api/search")
def search():
    load_dotenv(ENV, override=True)
    get_worker().submit("search")
    return jsonify(ok=True)


@app.get("/api/jobs")
def jobs():
    store.prune_jobs()
    return jsonify(store.get_jobs())


@app.post("/api/apply")
def apply():
    from bot import orchestrator
    ids = (request.json or {}).get("ids", [])
    w = get_worker()
    for j in store.get_jobs():
        if j["id"] in ids and j.get("status") == "blocked":   # you pressed Try again: re-open that site
            orchestrator.reopen_site(j.get("site_host") or orchestrator.host_of(j.get("url")))
    for i in ids:
        store.update_job(i, status="queued")
        w.submit("apply", job_id=i)
    return jsonify(queued=len(ids))


@app.post("/api/jobs/add")
def add_job():
    """A job link you pasted (any company careers page, Workday, Greenhouse, …). Applies straight away."""
    from bot import direct
    body = request.json or {}
    url = (body.get("url") or "").strip()
    if " " in url or not re.match(r"(https?://)?[\w-]+(\.[\w-]+)+(:\d+)?(/|\?|$)", url, re.I):
        return jsonify(error="That doesn't look like a web link."), 400
    job = direct.job_from_url(url)
    if any(j["id"] == job["id"] for j in store.get_jobs()):
        store.update_job(job["id"], status="queued")
    else:
        job["status"] = "queued"
        store.upsert_jobs([job])
        if not any(j["id"] == job["id"] for j in store.get_jobs()):
            return jsonify(error="You've already applied to (or skipped) this job."), 400
    get_worker().submit("apply", job_id=job["id"])
    return jsonify(job)


@app.post("/api/jobs/<job_id>/apply_anyway")
def apply_anyway(job_id):
    """The Screener said "not a fit" but you want to apply."""
    store.update_job(job_id, screen_override=True, status="queued", unanswered=[])
    get_worker().submit("apply", job_id=job_id)
    return jsonify(ok=True)


@app.post("/api/submit/<job_id>")
def submit(job_id):
    store.update_job(job_id, status="queued")
    get_worker().submit("submit", job_id=job_id)
    return jsonify(ok=True)


@app.post("/api/finish/<job_id>")
def finish(job_id):
    get_worker().submit("finish", job_id=job_id)
    return jsonify(ok=True)


@app.post("/api/answers")
def answers():
    """Save answers typed next to the questions, then retry the job."""
    body = request.json or {}
    prof = store.get_profile()
    qa = prof.get("custom_answers") or []
    for q, a in (body.get("answers") or {}).items():
        q, a = q.strip(), a.strip()
        if not q or not a:
            continue
        qa = [x for x in qa if x.get("match", "").lower() != q.lower()]
        qa.append({"match": q, "answer": a})
    store.save_profile({"custom_answers": qa})
    if body.get("retry_id"):
        store.update_job(body["retry_id"], status="queued")
        get_worker().submit("apply", job_id=body["retry_id"])
    return jsonify(ok=True, count=len(qa))


@app.post("/api/jobs/<job_id>/status")
def set_status(job_id):
    st = (request.json or {}).get("status", "new")
    extra = {"applied_on": date.today().isoformat()} if st == "applied" else {}
    store.update_job(job_id, status=st, **extra)
    return jsonify(ok=True)


@app.post("/api/jobs/clear")
def clear():
    store.clear_jobs(keep_applied=True)
    return jsonify(ok=True)


@app.post("/api/tailor")
def tailor_jobs():
    load_dotenv(ENV, override=True)
    body = request.json or {}
    for i in body.get("ids", []):
        get_worker().submit("tailor", job_id=i, force=bool(body.get("force")))
    return jsonify(ok=True)


@app.route("/api/docs/<job_id>", methods=["GET", "POST"])
def docs(job_id):
    d = tailor.load(job_id)
    if d is None:
        return jsonify(ready=False)
    folder = tailor.job_dir(job_id)
    if request.method == "POST":
        from bot import learner
        new = (request.json or {}).get("cover_letter", d["cover_letter"])
        learner.record_edit(job_id, d["cover_letter"], new)   # your edits teach the writer (with your OK)
        if new.strip() != d["cover_letter"].strip():
            d["edited"] = True   # your own words: never rewritten automatically
        d["cover_letter"] = new
        get_worker().submit("learn_style")
        (folder / "documents.json").write_text(__import__("json").dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
        get_worker().submit("rerender", job_id=job_id)
    files = sorted(p.name for p in folder.glob("*.pdf"))
    return jsonify(ready=True, cover_letter=d["cover_letter"], match_notes=d.get("match_notes", ""), match=d.get("match"),
                   files=files, folder=str(folder))


@app.get("/files/<job_id>/<name>")
def doc_file(job_id, name):
    folder = tailor.job_dir(job_id)
    if not (folder / name).is_file():
        abort(404)
    return send_from_directory(folder, name)


@app.get("/api/inbox")
def inbox_info():
    st = store._read("inbox.json", {})
    return jsonify(last_check=st.get("last_check"), last_error=st.get("last_error"), log=st.get("log", [])[-25:],
                   news=[n for n in st.get("news", []) if not n.get("seen")])


@app.post("/api/inbox/check")
def inbox_check():
    load_dotenv(ENV, override=True)
    return jsonify(get_worker().check_inbox_now())


@app.post("/api/inbox/seen")
def inbox_seen():
    st = store._read("inbox.json", {})
    for n in st.get("news", []):
        n["seen"] = True
    store._write("inbox.json", st)
    return jsonify(ok=True)


@app.get("/api/stats")
def stats():
    from bot import learner
    return jsonify(learner.stats(int(request.args.get("days", 30))))


@app.get("/api/learner")
def learner_info():
    from bot import learner
    st = store._read("style.json", {})
    lessons = store._read("lessons.json", {})
    return jsonify(repeat_questions=learner.repeat_questions(), style_rules=st.get("rules", []),
                   style_proposals=st.get("proposals", []), replay=store._read("replay_results.json", {}),
                   playbooks={h: {"applied": p.get("applied", 0), "buttons": len(p.get("buttons", {}))}
                              for h, p in store._read("playbooks.json", {}).items()},
                   cv_lessons=lessons.get("cv_lessons", []), skill_gaps=lessons.get("skill_gaps", []))


@app.post("/api/learner/style")
def learner_style():
    """{"text": rule, "action": "approve" | "reject" | "remove"}"""
    from bot import learner
    b = request.json or {}
    if b.get("action") == "remove":
        learner.remove_style_rule(b.get("text", ""))
    else:
        learner.decide_style(b.get("text", ""), b.get("action") == "approve")
    return jsonify(ok=True)


@app.post("/api/learner/replay")
def learner_replay():
    get_worker().submit("replay")
    return jsonify(ok=True)


@app.post("/api/autopilot/run")
def autopilot_run():
    return jsonify(get_worker().run_autopilot_now())


@app.get("/api/events")
def events_log():
    from bot import orchestrator
    return jsonify(orchestrator.events(request.args.get("job"), limit=int(request.args.get("limit", 300))))


@app.route("/api/sites", methods=["GET", "POST"])
def sites():
    """Sites paused by the circuit breaker; POST {"reopen": host} to re-open one."""
    from bot import orchestrator
    if request.method == "POST":
        orchestrator.reopen_site((request.json or {}).get("reopen", ""))
    return jsonify(orchestrator.paused_sites())


@app.get("/api/status")
def status():
    w = get_worker()
    return jsonify(busy=w.busy, queue=w.q.qsize(), log=w.log_lines[-150:],
                   applied_today=store.applied_today(), logged_in=w.logged_in)


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5055"))
    if relay.RELAY_MODE:
        print(f"Always-on link (relay) listening on port {port}.")
        app.run(host="0.0.0.0", port=port, threaded=True)
        raise SystemExit
    relay.start_laptop_sync(app, log=lambda m: get_worker().log(m))
    if PHONE_ACCESS:
        print("\n📱 Phone access is ON (password required). On your phone open:")
        if anywhere_link(port):
            print(f"     {anywhere_link(port)}    (works anywhere, any network)")
        for a in phone_addresses(port):
            print(f"     {a['url']}    ({a['kind']})")
        print("   If Windows asks whether to allow Python on networks, allow Private networks only.\n")
    if os.getenv("NO_BROWSER") != "1":
        webbrowser.open(f"http://localhost:{port}")
    app.run(host="0.0.0.0" if PHONE_ACCESS else "127.0.0.1", port=port, threaded=True)

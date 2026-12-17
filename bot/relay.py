"""The always-on link: a small copy of the app on a server that never switches off.

  phone ──> relay (server, always on) <── laptop (does the real work when it's on)

* RELAY MODE (on the server, RELAY_MODE=yes). It shows the laptop's latest data: jobs, questions, news,
  stats. Whatever you do there (answer a question, paste a link, press Apply, change a setting) is saved as a
  to-do and shown straight away. No job-site passwords live on the server, and it never opens a browser.
* LAPTOP SIDE (RELAY_URL + RELAY_TOKEN in the laptop's .env). Every 20 seconds while the app runs, the laptop
  fetches the to-dos, does each one exactly as if you had clicked it on the laptop, then sends its data back up.

The laptop and the server share one secret, RELAY_TOKEN. Your .env, the browser profile with your sign-ins,
and your CV files never leave the laptop.
"""
import gzip
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

from . import store, tailor

RELAY_MODE = os.getenv("RELAY_MODE", "").strip().lower() in ("1", "yes", "true", "on")
RELAY_URL = os.getenv("RELAY_URL", "").strip().rstrip("/")
RELAY_TOKEN = os.getenv("RELAY_TOKEN", "").strip()
INTERNAL = secrets.token_hex(16)        # marks requests the app makes to itself (never leaves this process)
SYNC_EVERY = 20
CACHED = ("/api/status", "/api/env", "/api/phone")   # laptop-only answers the server shows as last seen

_NOT_SYNCED = {"secret_key", "relay_commands.json", "relay_meta.json", "relay_state.json"}
_FILE_OK = re.compile(r"^[A-Za-z0-9_.-]+\.(json|jsonl)$")
_JSONL_MAX = 400_000      # only the latest part of long logs
_lock = threading.Lock()


def token_ok(header):
    if len(RELAY_TOKEN) < 24:
        return False
    given = (header or "").removeprefix("Bearer ").strip()
    return hmac.compare_digest(given.encode(), RELAY_TOKEN.encode())


# ── server side ───────────────────────────────────────────────────────
def _cmds():
    return store._read("relay_commands.json", {"next": 1, "items": []})


def device(user_agent):
    """'phone', 'tablet' or 'laptop', from the browser's own description of itself."""
    ua = user_agent or ""
    if "iPad" in ua or ("Android" in ua and "Mobile" not in ua):
        return "tablet"
    return "phone" if re.search(r"iPhone|iPod|Android|Windows Phone|Mobile", ua) else "laptop"


def record(method, path, body, device="phone"):
    """A change you made on the always-on link: keep it for the laptop."""
    with _lock:
        c = _cmds()
        c["items"].append({"id": c["next"], "method": method, "path": path, "json": body, "device": device,
                           "at": datetime.now().isoformat(timespec="seconds")})
        c["next"] += 1
        store._write("relay_commands.json", c)


def pending(after=0):
    return [x for x in _cmds()["items"] if x["id"] > after]


def ack(upto):
    with _lock:
        c = _cmds()
        c["items"] = [x for x in c["items"] if x["id"] > upto]
        store._write("relay_commands.json", c)


def meta():
    return store._read("relay_meta.json", {"last_seen": 0, "cached": {}})


def receive(payload, replay):
    """The laptop's latest data. Saves it, then re-applies your to-dos the laptop hasn't done yet,
    so what you see on the link stays up to date. Returns how many files were updated."""
    n = 0
    for name, text in (payload.get("files") or {}).items():
        if not _FILE_OK.match(name) or name in _NOT_SYNCED:
            continue
        p = store.DATA / name
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(p)
        n += 1
    for job_id, text in (payload.get("docs") or {}).items():
        (tailor.job_dir(job_id) / "documents.json").write_text(text, encoding="utf-8")
    m = meta()
    m["last_seen"] = time.time()
    m["cached"].update({k: v for k, v in (payload.get("cached") or {}).items() if k in CACHED})
    store._write("relay_meta.json", m)
    if n:
        for cmd in pending(int(payload.get("applied_upto") or 0)):
            replay(cmd)
    return n


def status():
    m = meta()
    seen = m.get("last_seen") or 0
    return {"mode": "relay", "laptop_online": time.time() - seen < 3 * SYNC_EVERY + 15,
            "laptop_last_seen": seen,   # seconds; the page shows it in your own time zone
            "waiting": len(pending())}


class Stand_in:
    """Takes the worker's place on the server: shows the laptop's last status, starts nothing."""
    def __init__(self):
        st = meta()["cached"].get("/api/status") or {}
        self.busy = st.get("busy", "")
        self.log_lines = st.get("log", [])
        self.logged_in = st.get("logged_in", {})
        self.q = type("Q", (), {"qsize": staticmethod(lambda: st.get("queue", 0))})()

    def submit(self, *a, **k):
        pass

    def __getattr__(self, name):    # check_inbox_now, run_autopilot_now, ...
        return lambda *a, **k: {"started": True, "why": "", "for_laptop": True}


# ── laptop side ───────────────────────────────────────────────────────
LAPTOP = {"ok": None, "last_sync": "", "error": "", "done": 0}


def _http(method, path, body=None):
    data = None
    headers = {"Authorization": f"Bearer {RELAY_TOKEN}", "User-Agent": "job-auto-apply"}
    if body is not None:
        data = gzip.compress(json.dumps(body, ensure_ascii=False).encode())
        headers.update({"Content-Type": "application/json", "Content-Encoding": "gzip"})
    req = urllib.request.Request(RELAY_URL + path, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


def _snapshot():
    files = {}
    for p in sorted(store.DATA.iterdir()):
        if p.is_file() and _FILE_OK.match(p.name) and p.name not in _NOT_SYNCED:
            text = p.read_text(encoding="utf-8", errors="ignore")
            if p.suffix == ".jsonl" and len(text) > _JSONL_MAX:
                text = text[-_JSONL_MAX:].split("\n", 1)[-1]
            files[p.name] = text
    docs = {}
    for j in store.get_jobs():
        if j.get("docs_ready") and j.get("status") != "applied":
            f = tailor.job_dir(j["id"]) / "documents.json"
            if f.exists():
                docs[j["id"]] = f.read_text(encoding="utf-8", errors="ignore")
    return files, docs


def start_laptop_sync(app, log=print):
    """Run the to-dos from the always-on link and send it the laptop's data, every 20 seconds."""
    if RELAY_MODE or not RELAY_URL:
        return
    if len(RELAY_TOKEN) < 24:
        log("⚠ RELAY_URL is set but RELAY_TOKEN is missing or too short (24+ characters): not syncing.")
        return

    def loop():
        state = store._read("relay_state.json", {"done_upto": 0})
        last_hash, last_full = "", 0
        while True:
            try:
                todo = _http("GET", f"/relay/commands?after={state['done_upto']}").get("items", [])
                with app.test_client() as c:
                    for cmd in todo:
                        r = c.open(cmd["path"], method=cmd["method"], json=cmd.get("json"),
                                   headers={"X-Internal": INTERNAL})
                        state["done_upto"] = cmd["id"]
                        store._write("relay_state.json", state)
                        LAPTOP["done"] += 1
                        log(f"From your {cmd.get('device', 'phone')} (always-on link): {cmd['path'].removeprefix('/api/')}"
                            + ("" if r.status_code < 400 else f" (didn't work: {r.status_code})"))
                    cached = {}
                    for path in CACHED:
                        r = c.get(path, headers={"X-Internal": INTERNAL})
                        if r.status_code == 200:
                            cached[path] = r.get_json()
                if todo:
                    _http("POST", "/relay/ack", {"upto": state["done_upto"]})
                files, docs = _snapshot()
                h = hashlib.sha1(json.dumps([files, docs], sort_keys=True).encode()).hexdigest()
                body = {"cached": cached, "applied_upto": state["done_upto"]}
                if h != last_hash or time.time() - last_full > 600:
                    body.update(files=files, docs=docs)
                    last_hash, last_full = h, time.time()
                _http("POST", "/relay/snapshot", body)
                LAPTOP.update(ok=True, error="", last_sync=datetime.now().isoformat(timespec="seconds"))
            except urllib.error.HTTPError as e:
                LAPTOP.update(ok=False, error=f"the always-on link answered {e.code}"
                              + (" (RELAY_TOKEN doesn't match the server's)" if e.code == 401 else ""))
                last_hash = ""
            except Exception as e:   # offline, server asleep, ...: try again next round
                LAPTOP.update(ok=False, error=f"can't reach the always-on link ({e.__class__.__name__})")
                last_hash = ""
            time.sleep(SYNC_EVERY)

    threading.Thread(target=loop, daemon=True).start()
    log(f"Syncing with your always-on link ({RELAY_URL}) every {SYNC_EVERY} seconds.")

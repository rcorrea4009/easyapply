"""Job Auto-Apply — local website.  Run:  python app.py   then open http://localhost:5055"""
import os
import shutil
import webbrowser
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, abort, jsonify, render_template, request, send_from_directory

HERE = Path(__file__).resolve().parent
ENV = HERE / ".env"
if not ENV.exists():
    shutil.copy(HERE / ".env.example", ENV)
load_dotenv(ENV, override=True)

from bot import store, tailor  # noqa: E402
from bot.worker import get_worker  # noqa: E402

app = Flask(__name__)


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
    })


@app.get("/api/company_accounts")
def company_accounts():
    from bot.common import company_accounts as ca
    return jsonify(ca())


@app.post("/api/login/<portal>")
def login(portal):
    load_dotenv(ENV, override=True)
    get_worker().submit("login", portal=portal)
    return jsonify(ok=True)


@app.post("/api/search")
def search():
    load_dotenv(ENV, override=True)
    get_worker().submit("search")
    return jsonify(ok=True)


@app.get("/api/jobs")
def jobs():
    store.prune_applied()
    return jsonify(store.get_jobs())


@app.post("/api/apply")
def apply():
    ids = (request.json or {}).get("ids", [])
    w = get_worker()
    for i in ids:
        store.update_job(i, status="queued")
        w.submit("apply", job_id=i)
    return jsonify(queued=len(ids))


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
        d["cover_letter"] = (request.json or {}).get("cover_letter", d["cover_letter"])
        (folder / "documents.json").write_text(__import__("json").dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
        get_worker().submit("rerender", job_id=job_id)
    files = sorted(p.name for p in folder.glob("*.pdf"))
    return jsonify(ready=True, cover_letter=d["cover_letter"], match_notes=d.get("match_notes", ""),
                   files=files, folder=str(folder))


@app.get("/files/<job_id>/<name>")
def doc_file(job_id, name):
    folder = tailor.job_dir(job_id)
    if not (folder / name).is_file():
        abort(404)
    return send_from_directory(folder, name)


@app.get("/api/status")
def status():
    w = get_worker()
    return jsonify(busy=w.busy, queue=w.q.qsize(), log=w.log_lines[-150:],
                   applied_today=store.applied_today(), logged_in=w.logged_in)


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5055"))
    if os.getenv("NO_BROWSER") != "1":
        webbrowser.open(f"http://localhost:{port}")
    app.run(host="127.0.0.1", port=port, threaded=True)

import os
import json
import re
import base64
import uuid
import datetime
import hashlib
import hmac
import secrets
from flask import (Flask, request, jsonify, send_from_directory, Response, g)

import sqlcipher3 as sqlite3
from urllib.parse import urlsplit

DB_PATH = os.environ.get("DB_PATH", "/data/storyvault.db")
KEY_PATH = os.environ.get("DB_KEY_PATH", "/data/vault.key")
PORT = int(os.environ.get("PORT", "8000"))
# Pre-accounts versions encrypted the DB with sha256(VAULT_PASSWORD).
# Used only to migrate existing databases to the new key file.
LEGACY_PASSWORD = os.environ.get("VAULT_PASSWORD")

app = Flask(__name__, static_folder="static", static_url_path="/static")

_KEY = None


def _derive_key():
    env = os.environ.get("VAULT_KEY")
    if env:
        return hashlib.sha256(env.encode("utf-8")).hexdigest()
    if os.path.exists(KEY_PATH):
        with open(KEY_PATH, "r", encoding="utf-8") as f:
            return hashlib.sha256(f.read().strip().encode("utf-8")).hexdigest()
    os.makedirs(os.path.dirname(KEY_PATH), exist_ok=True)
    token = secrets.token_hex(32)
    with open(KEY_PATH, "w", encoding="utf-8") as f:
        f.write(token + "\n")
    try:
        os.chmod(KEY_PATH, 0o600)
    except OSError:
        pass
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _open(key_hex=None):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    if key_hex:
        conn.execute(f"PRAGMA key = \"x'{key_hex}'\"")
    return conn


def _encrypt_to(conn, key_hex):
    """Convert the currently-open DB to `key_hex` encryption via export."""
    enc_tmp = DB_PATH + ".enc"
    if os.path.exists(enc_tmp):
        os.remove(enc_tmp)
    conn.execute(f"ATTACH DATABASE \"{enc_tmp}\" AS enc KEY \"x'{key_hex}'\"")
    conn.execute("SELECT sqlcipher_export('enc')")
    conn.execute("DETACH DATABASE enc")
    conn.close()
    os.replace(enc_tmp, DB_PATH)


def get_db():
    global _KEY
    if _KEY is None:
        _KEY = _derive_key()
    conn = _open(_KEY)
    try:
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        return conn  # encrypted, readable with current key
    except sqlite3.DatabaseError:
        pass
    conn.close()
    conn = _open()  # no key: plaintext file, or encrypted-with-legacy-key
    try:
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except sqlite3.DatabaseError:
        conn.close()
        if not LEGACY_PASSWORD:
            raise RuntimeError("Cannot open vault with this key. Check your data volume and VAULT_KEY.")
        conn = _open(hashlib.sha256(
            LEGACY_PASSWORD.encode("utf-8")).hexdigest())
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    _encrypt_to(conn, _KEY)
    return _open(_KEY)


# ---------------------------------------------------------------- auth utils

OPEN_PATHS = {"/favicon.ico", "/static/favicon.svg", "/static/favicon.png",
              "/static/code.svg", "/static/apple-touch-icon.png",
              "/static/settings.js", "/static/settings.css", "/", "/api/bootstrap", "/api/login", "/api/setup"}


def hash_password(pw):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"),
                                 salt.encode("utf-8"), 200_000).hex()
    return f"{salt}${digest}"


def verify_password(pw, stored):
    try:
        salt, digest = stored.split("$", 1)
    except ValueError:
        return False
    check = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"),
                                salt.encode("utf-8"), 200_000).hex()
    return hmac.compare_digest(check, digest)


def current_user():
    if "user" in g:
        return g.user
    user = None
    auth = request.authorization
    if auth and auth.username:
        with get_db() as conn:
            row = conn.execute("SELECT * FROM users WHERE username=?",
                               (auth.username,)).fetchone()
        if row and verify_password(auth.password or "", row["pw_hash"]):
            user = dict(row)
    if user is None:
        token = request.cookies.get("vault_session")
        if token:
            with get_db() as conn:
                row = conn.execute(
                    "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id"
                    " WHERE s.token = ?", (token,)).fetchone()
            if row:
                user = dict(row)
    g.user = user
    return user


def is_master(user):
    return bool(user and user["is_master"])


def project_level(user, pid):
    """'master' | 'edit' | 'view' | None for the given user/project."""
    if is_master(user):
        return "master"
    if not user:
        return None
    with get_db() as conn:
        row = conn.execute(
            "SELECT level FROM perms WHERE user_id=? AND project_id=?",
            (user["id"], pid)).fetchone()
    return row["level"] if row else None


def element_filter(user):
    """SQL WHERE fragment + args limiting elements to what `user` may see."""
    if is_master(user):
        return "1=1", []
    return "((visibility = 'shared') OR (owner_id = ?))", [user["id"]]


@app.before_request
def require_auth():
    origin = request.headers.get("Origin")
    if request.host.split(":")[0] not in ("127.0.0.1", "localhost"):
        return jsonify(error="Use the local Story Vault URL"), 403
    if origin and urlsplit(origin).netloc != request.host:
        return jsonify(error="Cross-origin request refused"), 403
    if request.method in ("POST","PUT","DELETE") and request.path != "/api/import" and request.content_length and not request.is_json:
        return jsonify(error="Expected JSON"), 415
    if request.path in OPEN_PATHS:
        return None
    if current_user() is None:
        # No WWW-Authenticate header on purpose: Chromium's native Basic-auth
        # dialog intercepts 401s and can block fetch/navigation. Agents use
        # `curl -u username:password ...` (preemptive Basic auth).
        return jsonify({"error": "authentication required"}), 401
    return None


@app.after_request
def private_response(reply):
    reply.headers["Cache-Control"] = "no-store"
    reply.headers["X-Frame-Options"] = "DENY"
    reply.headers["X-Content-Type-Options"] = "nosniff"
    reply.headers["Referrer-Policy"] = "no-referrer"
    return reply


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def public_user(row):
    return {"id": row["id"], "username": row["username"],
            "is_master": bool(row["is_master"]),
            "created_at": row["created_at"]}


def set_session_cookie(resp, user_id):
    token = secrets.token_hex(32)
    with get_db() as conn:
        conn.execute("INSERT INTO sessions (token, user_id, created_at)"
                     " VALUES (?,?,?)", (token, user_id, now()))
    resp.set_cookie("vault_session", token, httponly=True, samesite="Lax")
    return resp


# ---------------------------------------------------------------- schema

def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    with get_db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS prompt_presets (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, name TEXT NOT NULL COLLATE NOCASE,
            prompt TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(owner_id,name))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS project_genres (
            project_id TEXT PRIMARY KEY, name TEXT NOT NULL, prompt TEXT NOT NULL)""")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                synopsis TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )""")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS elements (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'note',
                name TEXT NOT NULL,
                tags TEXT DEFAULT '',
                body TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                visibility TEXT NOT NULL DEFAULT 'shared',
                owner_id TEXT
            )""")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL UNIQUE,
                pw_hash TEXT NOT NULL,
                is_master INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )""")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                created_at TEXT NOT NULL
            )""")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS perms (
                user_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                level TEXT NOT NULL DEFAULT 'view',
                PRIMARY KEY (user_id, project_id)
            )""")
        # migrate pre-accounts element table
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(elements)")}
        if "visibility" not in cols:
            conn.execute("ALTER TABLE elements ADD COLUMN visibility"
                         " TEXT NOT NULL DEFAULT 'shared'")
        if "owner_id" not in cols:
            conn.execute("ALTER TABLE elements ADD COLUMN owner_id TEXT")
        if "status" not in cols:
            conn.execute("ALTER TABLE elements ADD COLUMN status"
                         " TEXT NOT NULL DEFAULT 'proposed'")


        if "custom_values" not in cols:
            conn.execute("ALTER TABLE elements ADD COLUMN custom_values TEXT NOT NULL DEFAULT '{}'")
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")


init_db()


DEFAULT_BRAND = {"name": "Story Vault", "icon": "book"}
DEFAULT_LAYOUT = {
    "revision": 0,
    "removed": [],
    "labels": {"name": "Name", "kind": "Type", "status": "Status",
               "tags": "Tags", "body": "Content"},
    "fields": [],
    "types": [
        {"id": key, "label": label}
        for key, label in (
            ("character", "Character"), ("location", "Location"), ("plot", "Plot"),
            ("note", "Note"), ("other", "Other"), ("voice", "Voice DNA"),
            ("reference", "Reference"), ("psychology", "Psychology"),
            ("canon", "Canon"), ("rejected", "Rejected"), ("reader", "Reader"),
            ("handoff", "Handoff"))
    ],
}


def get_setting(conn, key, default):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default


def set_setting(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
                 (key, json.dumps(value)))


def valid_label(text):
    return isinstance(text, str) and 0 < len(text.strip()) <= 48 and text.isprintable()


@app.get("/favicon.ico")
def favicon():
    return send_from_directory("static", "favicon.ico")


@app.put("/api/branding")
def branding():
    if not is_master(current_user()):
        return jsonify(error="Master access required"), 403
    data = request.get_json()
    name, icon = data.get("name"), data.get("icon")
    if not valid_label(name):
        return jsonify(error="Enter an app name of 1 to 48 characters."), 400
    if icon not in ("book", "code"):
        prefix = "data:image/png;base64,"
        if not isinstance(icon, str) or len(icon) > 140000 or not icon.startswith(prefix):
            return jsonify(error="Choose a smaller PNG icon."), 400
        try:
            raw = base64.b64decode(icon[len(prefix):], validate=True)
        except ValueError:
            raw = b""
        if not raw.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + (128).to_bytes(4,"big") * 2):
            return jsonify(error="Expected a 128 pixel square PNG."), 400
    brand = {"name": name.strip(), "icon": icon}
    with get_db() as conn:
        set_setting(conn, "brand", brand)
    return jsonify(brand)


def validate_layout(data):
    if not isinstance(data, dict):
        return False
    removed = data.get("removed", [])
    if not isinstance(removed, list) or any(k not in ("tags","body","status") for k in removed):
        return False
    labels = data.get("labels")
    if not isinstance(labels, dict) or labels.keys() != DEFAULT_LAYOUT["labels"].keys():
        return False
    if not all(valid_label(v) for v in labels.values()):
        return False
    standard = {t["id"] for t in DEFAULT_LAYOUT["types"]}
    for key in ("fields", "types"):
        items = data.get(key)
        if not isinstance(items, list) or len(items) > 40:
            return False
        ids = set()
        names = {v.strip().casefold() for v in labels.values()} if key == "fields" else set()
        if key == "fields" and len(names) != len(labels):
            return False
        for item in items:
            if not isinstance(item, dict) or not valid_label(item.get("label")):
                return False
            ident = item.get("id")
            name = item["label"].strip().casefold()
            if not isinstance(ident, str) or ident in ids or name in names:
                return False
            if not re.fullmatch(r"x[a-f0-9]{16}", ident) and not (key == "types" and ident in standard):
                return False
            if key == "fields" and item.get("type") not in ("text", "multiline"):
                return False
            if set(item) != ({"id","label","type"} if key == "fields" else {"id","label"}):
                return False
            ids.add(ident)
            names.add(name)
        if key == "types" and "other" not in ids:
            return False
    return True


def layout_for(conn, pid):
    return get_setting(conn, "layout:"+pid, DEFAULT_LAYOUT)


@app.route("/api/projects/<pid>/layout", methods=["GET", "PUT"])
def project_layout(pid):
    user = current_user()
    if not project_level(user, pid) or (request.method == "PUT" and not is_master(user)):
        return jsonify(error="Access denied"), 403
    with get_db() as conn:
        if not conn.execute("SELECT 1 FROM projects WHERE id=?", (pid,)).fetchone():
            return jsonify(error="Missing project"), 404
        old = layout_for(conn, pid)
        if request.method == "GET":
            return jsonify(old)
        data = request.get_json()
        if not validate_layout(data):
            return jsonify(error="Use unique labels of 1–48 characters and at most 40 fields or types."), 400
        if data.get("revision") != old["revision"]:
            return jsonify(error="Layout changed. Reopen settings before saving."), 409
        fields = {f["id"] for f in data["fields"]}
        types = {t["id"] for t in data["types"]}
        deleted = {f["id"] for f in old["fields"]} - fields
        retired = {t["id"] for t in old["types"]} - types
        cleared = set(data.get("removed", [])) - set(old.get("removed", []))
        if (deleted or retired or cleared) and data.get("confirmRemoval") is not True:
            return jsonify(error="Confirm removal of fields or types."), 409
        for key in cleared:
            # Only fixed statements can address built-in columns.
            conn.execute({
                "tags": "UPDATE elements SET tags='' WHERE project_id=?",
                "body": "UPDATE elements SET body='' WHERE project_id=?",
                "status": "UPDATE elements SET status='proposed' WHERE project_id=?"
            }[key], (pid,))
        if deleted:
            for row in conn.execute("SELECT id, custom_values FROM elements WHERE project_id=?", (pid,)).fetchall():
                values = json.loads(row["custom_values"])
                if deleted.intersection(values):
                    kept = {k:v for k,v in values.items() if k in fields}
                    conn.execute("UPDATE elements SET custom_values=? WHERE id=?",
                                 (json.dumps(kept), row["id"]))
        for kind in retired:
            conn.execute("UPDATE elements SET kind='other' WHERE project_id=? AND kind=?", (pid, kind))
        result = {key:data[key] for key in ("labels", "fields", "types")}
        result["removed"] = sorted(set(data.get("removed", [])))
        result["revision"] = old["revision"] + 1
        set_setting(conn, "layout:"+pid, result)
    return jsonify(result)


def element_record(row):
    result = dict(row)
    result["custom_values"] = json.loads(result["custom_values"])
    return result


def valid_element(data, layout):
    if not isinstance(data, dict) or data.get("layoutRevision",layout["revision"]) != layout["revision"]:
        return False
    if "kind" in data and data["kind"] not in [t["id"] for t in layout["types"]]:
        return False
    if "status" in data and data["status"] not in ("proposed", "approved", "canonical"):
        return False
    if not all(isinstance(data.get(k,""),str) for k in ("name","tags","body")):
        return False
    if "name" in data and not data["name"].strip():
        return False
    for key in layout.get("removed", []):
        if key in data and data[key] != ("proposed" if key == "status" else ""):
            return False
    values = data.get("custom_values", {})
    allowed = {f["id"] for f in layout["fields"]}
    return isinstance(values, dict) and all(
        k in allowed and isinstance(v,str) and len(v) <= 16000 for k,v in values.items())



# ---------------------------------------------------------------- setup/login

@app.get("/api/bootstrap")
def bootstrap():
    with get_db() as conn:
        brand = get_setting(conn, "brand", DEFAULT_BRAND)
        n = conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]
    user = current_user()
    return jsonify({"brand": brand, "setup_required": n == 0,
                    "authenticated": user is not None,
                    "user": public_user(user) if user else None})


@app.post("/api/setup")
def setup():
    data = request.get_json(force=True)
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    if not username or not password:
        return jsonify({"error": "username and password required"}), 400
    with get_db() as conn:
        if conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"] > 0:
            return jsonify({"error": "already set up"}), 409
        uid = uuid.uuid4().hex[:12]
        conn.execute(
            "INSERT INTO users (id, username, pw_hash, is_master, created_at)"
            " VALUES (?,?,?,1,?)", (uid, username, hash_password(password), now()))
        row = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    resp = jsonify({"ok": True, "user": public_user(row)})
    return set_session_cookie(resp, uid)


@app.post("/api/login")
def login():
    data = request.get_json(force=True)
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    with get_db() as conn:
        row = conn.execute("SELECT * FROM users WHERE username=?",
                           (username,)).fetchone()
    if not row or not verify_password(password, row["pw_hash"]):
        return jsonify({"error": "wrong username or password"}), 401
    resp = jsonify({"ok": True, "user": public_user(row)})
    return set_session_cookie(resp, row["id"])


@app.post("/api/logout")
def logout():
    token = request.cookies.get("vault_session")
    if token:
        with get_db() as conn:
            conn.execute("DELETE FROM sessions WHERE token=?", (token,))
    resp = jsonify({"ok": True})
    resp.delete_cookie("vault_session")
    return resp


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


# ---------------------------------------------------------------- users

@app.get("/api/users")
def list_users():
    user = current_user()
    if not is_master(user):
        return jsonify({"error": "master access required"}), 403
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY created_at").fetchall()
        perms = {}
        for r in conn.execute("SELECT * FROM perms").fetchall():
            perms.setdefault(r["user_id"], []).append(
                {"project_id": r["project_id"], "level": r["level"]})
    out = []
    for r in rows:
        u = public_user(r)
        u["perms"] = perms.get(r["id"], [])
        out.append(u)
    return jsonify(out)


@app.post("/api/users")
def create_user():
    user = current_user()
    if not is_master(user):
        return jsonify({"error": "master access required"}), 403
    data = request.get_json(force=True)
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    if not username or not password:
        return jsonify({"error": "username and password required"}), 400
    uid = uuid.uuid4().hex[:12]
    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO users (id, username, pw_hash, is_master, created_at)"
                " VALUES (?,?,?,0,?)", (uid, username, hash_password(password), now()))
    except sqlite3.IntegrityError:
        return jsonify({"error": "username already exists"}), 409
    return jsonify({"id": uid, "username": username}), 201


@app.put("/api/users/<uid>")
def update_user(uid):
    user = current_user()
    if not is_master(user):
        return jsonify({"error": "master access required"}), 403
    data = request.get_json(force=True)
    fields, vals = [], []
    if "password" in data and data["password"]:
        fields.append("pw_hash=?"); vals.append(hash_password(data["password"]))
    if uid == user["id"] and "is_master" in data and not data["is_master"]:
        return jsonify(error="You cannot remove your own master access."), 400
    if "is_master" in data:
        fields.append("is_master=?"); vals.append(int(bool(data["is_master"])))
    if not fields:
        return jsonify({"ok": True})
    vals.append(uid)
    with get_db() as conn:
        if data.get("password") or "is_master" in data:
            conn.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        conn.execute(f"UPDATE users SET {', '.join(fields)} WHERE id=?", vals)
    return jsonify({"ok": True})


@app.delete("/api/users/<uid>")
def delete_user(uid):
    user = current_user()
    if not is_master(user):
        return jsonify({"error": "master access required"}), 403
    if uid == user["id"]:
        return jsonify({"error": "you cannot delete your own account"}), 400
    with get_db() as conn:
        conn.execute("DELETE FROM prompt_presets WHERE owner_id=?", (uid,))
        conn.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        conn.execute("DELETE FROM perms WHERE user_id=?", (uid,))
        conn.execute("DELETE FROM users WHERE id=?", (uid,))
    return jsonify({"ok": True})


@app.put("/api/users/<uid>/perms")
def set_user_perms(uid):
    user = current_user()
    if not is_master(user):
        return jsonify({"error": "master access required"}), 403
    data = request.get_json(force=True)
    perms = data.get("perms") or []
    with get_db() as conn:
        conn.execute("DELETE FROM perms WHERE user_id=?", (uid,))
        for p in perms:
            level = p.get("level")
            pid = p.get("project_id")
            if pid and level in ("view", "edit"):
                conn.execute(
                    "INSERT OR REPLACE INTO perms (user_id, project_id, level)"
                    " VALUES (?,?,?)", (uid, pid, level))
    return jsonify({"ok": True})


# ---------------------------------------------------------------- projects

@app.get("/api/projects")
def list_projects():
    user = current_user()
    with get_db() as conn:
        if is_master(user):
            rows = conn.execute(
                "SELECT * FROM projects ORDER BY updated_at DESC").fetchall()
        else:
            rows = conn.execute(
                "SELECT p.*, pr.level FROM projects p"
                " JOIN perms pr ON pr.project_id = p.id"
                " WHERE pr.user_id = ? ORDER BY p.updated_at DESC",
                (user["id"],)).fetchall()
        vis_sql, vis_args = element_filter(user)
        counts = {r["project_id"]: r["n"] for r in conn.execute(
            f"SELECT project_id, COUNT(*) n FROM elements WHERE {vis_sql}"
            " GROUP BY project_id", vis_args).fetchall()}
    out = []
    for r in rows:
        p = dict(r)
        p["element_count"] = counts.get(p["id"], 0)
        p["level"] = r["level"] if "level" in r.keys() else (
            "master" if is_master(user) else None)
        out.append(p)
    return jsonify(out)


@app.post("/api/projects")
def create_project():
    user = current_user()
    if not is_master(user):
        return jsonify({"error": "master access required"}), 403
    data = request.get_json(force=True)
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "name required"}), 400
    pid = uuid.uuid4().hex[:12]
    ts = now()
    with get_db() as conn:
        conn.execute(
            "INSERT INTO projects (id, name, synopsis, created_at, updated_at)"
            " VALUES (?,?,?,?,?)",
            (pid, name, data.get("synopsis") or "", ts, ts))
    return jsonify({"id": pid, "name": name,
                    "synopsis": data.get("synopsis") or ""}), 201


@app.put("/api/projects/<pid>")
def update_project(pid):
    user = current_user()
    if project_level(user, pid) not in ("master", "edit"):
        return jsonify({"error": "edit access required"}), 403
    data = request.get_json(force=True)
    fields, vals = [], []
    if "name" in data:
        fields.append("name=?"); vals.append(data["name"])
    if "synopsis" in data:
        fields.append("synopsis=?"); vals.append(data["synopsis"])
    if not fields:
        return jsonify({"ok": True})
    fields.append("updated_at=?"); vals.append(now())
    vals.append(pid)
    with get_db() as conn:
        conn.execute(f"UPDATE projects SET {', '.join(fields)} WHERE id=?", vals)
    return jsonify({"ok": True})


@app.delete("/api/projects/<pid>")
def delete_project(pid):
    user = current_user()
    if not is_master(user):
        return jsonify({"error": "master access required"}), 403
    with get_db() as conn:
        conn.execute("DELETE FROM settings WHERE key=?", ("layout:"+pid,))
        conn.execute("DELETE FROM project_genres WHERE project_id=?", (pid,))
        conn.execute("DELETE FROM elements WHERE project_id=?", (pid,))
        conn.execute("DELETE FROM perms WHERE project_id=?", (pid,))
        conn.execute("DELETE FROM projects WHERE id=?", (pid,))
    return jsonify({"ok": True})


# ---------------------------------------------------------------- elements

@app.get("/api/projects/<pid>/elements")
def list_elements(pid):
    user = current_user()
    level = project_level(user, pid)
    if level is None:
        return jsonify({"error": "no access to this project"}), 403
    kind = request.args.get("kind")
    q = (request.args.get("q") or "").lower()
    vis_sql, vis_args = element_filter(user)
    sql = f"SELECT * FROM elements WHERE project_id=? AND {vis_sql}"
    args = [pid] + vis_args
    if kind and kind != "all":
        sql += " AND kind=?"
        args.append(kind)
    sql += " ORDER BY updated_at DESC"
    with get_db() as conn:
        rows = [element_record(r) for r in conn.execute(sql, args).fetchall()]
    if q:
        rows = [r for r in rows
                if q in (r["name"] + " " + r["tags"] + " " + r["body"] + " " + " ".join(r["custom_values"].values())).lower()]
    return jsonify(rows)


def _get_element(eid):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM elements WHERE id=?", (eid,)).fetchone()
    return dict(row) if row else None


def _can_touch(user, el):
    """May this user edit/delete element `el`?"""
    level = project_level(user, el["project_id"])
    if level is None:
        return False
    if is_master(user):
        return True
    if el.get("visibility") == "private" and el.get("owner_id") != user["id"]:
        return False
    return level == "edit"


@app.post("/api/projects/<pid>/elements")
def create_element(pid):
    user = current_user()
    if project_level(user, pid) not in ("master", "edit"):
        return jsonify({"error": "edit access required"}), 403
    data = request.get_json(force=True)
    with get_db() as conn:
        layout = layout_for(conn, pid)
    if not valid_element(data, layout) or not data.get("name"):
        return jsonify(error="Check the name and fields or reload the project layout."), 400
    name = data["name"].strip()
    default_kind = "note" if any(t["id"] == "note" for t in layout["types"]) else "other"
    visibility = data.get("visibility")
    if visibility not in ("shared", "private"):
        visibility = "shared"
    status = data.get("status")
    if status not in ("proposed", "approved", "canonical"):
        status = "proposed"
    eid = uuid.uuid4().hex[:12]
    ts = now()
    with get_db() as conn:
        conn.execute(
            """INSERT INTO elements (id, project_id, kind, name, tags, body,
                                    created_at, updated_at, visibility, owner_id,
                                    status, custom_values)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (eid, pid, data.get("kind") or default_kind, name,
             data.get("tags") or "", data.get("body") or "", ts, ts,
             visibility, user["id"], status, json.dumps(data.get("custom_values", {}))))
    return jsonify({"id": eid, "project_id": pid}), 201


@app.put("/api/elements/<eid>")
def update_element(eid):
    user = current_user()
    el = _get_element(eid)
    if el is None:
        return jsonify({"error": "not found"}), 404
    if not _can_touch(user, el):
        return jsonify({"error": "edit access required"}), 403
    data = request.get_json(force=True)
    with get_db() as conn:
        if not valid_element(data, layout_for(conn, el["project_id"])):
            return jsonify(error="Invalid field or stale layout. Reload the project."), 400
    if "custom_values" in data:
        data["custom_values"] = json.dumps(data["custom_values"])
    mapping = {"custom_values": "custom_values", "name": "name", "kind": "kind", "tags": "tags", "body": "body",
               "status": "status"}
    fields, vals = [], []
    for key, col in mapping.items():
        if key in data:
            fields.append(f"{col}=?"); vals.append(data[key])
    if "visibility" in data and data["visibility"] in ("shared", "private"):
        fields.append("visibility=?"); vals.append(data["visibility"])
    if not fields:
        return jsonify({"ok": True})
    fields.append("updated_at=?")
    vals.append(now())
    vals.append(eid)
    with get_db() as conn:
        conn.execute(f"UPDATE elements SET {', '.join(fields)} WHERE id=?", vals)
    return jsonify({"ok": True})


@app.delete("/api/elements/<eid>")
def delete_element(eid):
    user = current_user()
    el = _get_element(eid)
    if el is None:
        return jsonify({"error": "not found"}), 404
    if not _can_touch(user, el):
        return jsonify({"error": "edit access required"}), 403
    with get_db() as conn:
        conn.execute("DELETE FROM elements WHERE id=?", (eid,))
    return jsonify({"ok": True})


# ---------------------------------------------------------------- export/digest

@app.get("/api/projects/<pid>/export")
def export_project(pid):
    user = current_user()
    if project_level(user, pid) is None:
        return jsonify({"error": "no access to this project"}), 403
    vis_sql, vis_args = element_filter(user)
    with get_db() as conn:
        p = conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        els = conn.execute(
            f"SELECT * FROM elements WHERE project_id=? AND {vis_sql}"
            " ORDER BY kind, name", [pid] + vis_args).fetchall()
        layout = layout_for(conn, pid)
    return jsonify({"project": dict(p) if p else None, "layout":layout,
                    "elements": [element_record(r) for r in els]})


@app.get("/api/presets")
def presets():
    with get_db() as conn:
        rows = conn.execute("SELECT id,name,prompt,updated_at FROM prompt_presets WHERE owner_id=? ORDER BY name",
                            (current_user()["id"],)).fetchall()
    return jsonify([dict(row) for row in rows])


@app.post("/api/presets")
@app.put("/api/presets/<preset>")
@app.delete("/api/presets/<preset>")
def edit_preset(preset=None):
    uid = current_user()["id"]
    if not request.is_json:
        return jsonify(error="Expected JSON"), 415
    data = request.get_json()
    if not isinstance(data, dict):
        return jsonify(error="Expected an object"), 400
    name, prompt = data.get("name"), data.get("prompt")
    if request.method != "DELETE" and not (
            isinstance(name, str) and 0 < len(name.strip()) <= 80
            and isinstance(prompt, str) and 0 < len(prompt.strip()) <= 16000):
        return jsonify(error="Enter a name and a prompt (up to 16,000 characters)."), 400
    try:
        with get_db() as conn:
            if preset is None:
                preset = uuid.uuid4().hex
                conn.execute("INSERT INTO prompt_presets VALUES(?,?,?,?,?)",
                             (preset,uid,name.strip(),prompt.strip(),now()))
            else:
                where = " WHERE id=? AND owner_id=? AND updated_at=?"
                args = (preset,uid,data.get("updated_at"))
                if request.method == "DELETE":
                    result = conn.execute("DELETE FROM prompt_presets"+where,args)
                else:
                    result = conn.execute("UPDATE prompt_presets SET name=?,prompt=?,updated_at=?"+where,
                                          (name.strip(),prompt.strip(),now())+args)
                if not result.rowcount:
                    return jsonify(error="Preset unavailable or changed. Reopen Presets."), 409
    except sqlite3.IntegrityError:
        return jsonify(error="You already have a preset with this name."), 409
    return jsonify(id=preset)


@app.get("/api/projects/<pid>/preset")
@app.put("/api/projects/<pid>/preset")
def project_preset(pid):
    user = current_user()
    level = project_level(user,pid)
    if not level or (request.method=="PUT" and level not in ("edit","master")):
        return jsonify(error="Insufficient project permissions"), 403
    with get_db() as conn:
        if not conn.execute("SELECT id FROM projects WHERE id=?", (pid,)).fetchone():
            return jsonify(error="Project not found"), 404
        if request.method == "PUT":
            data = request.get_json()
            if not isinstance(data,dict) or "id" not in data:
                return jsonify(error="Select a preset"), 400
            if data["id"] is None:
                conn.execute("DELETE FROM project_genres WHERE project_id=?", (pid,))
            else:
                row = conn.execute("SELECT name,prompt FROM prompt_presets WHERE id=? AND owner_id=? AND updated_at=?",
                                   (data["id"],user["id"],data.get("updated_at"))).fetchone()
                if not row:
                    return jsonify(error="Save or reload your preset first."), 409
                conn.execute("INSERT OR REPLACE INTO project_genres VALUES(?,?,?)",(pid,row["name"],row["prompt"]))
        row = conn.execute("SELECT name,prompt FROM project_genres WHERE project_id=?", (pid,)).fetchone()
    return jsonify(preset=dict(row) if row else None)


@app.get("/api/projects/<pid>/digest")
def digest(pid):
    """Markdown digest of a project — handy for agents and prompt building.

    Plot elements tagged with "chapter" are grouped under "Chapter summaries".
    Characters become the "Personae dramatis" listing.
    """
    user = current_user()
    if project_level(user, pid) is None:
        return jsonify({"error": "no access to this project"}), 403
    vis_sql, vis_args = element_filter(user)
    with get_db() as conn:
        p = conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        els = conn.execute(
            f"SELECT * FROM elements WHERE project_id=? AND {vis_sql}"
            " ORDER BY name", [pid] + vis_args).fetchall()
    if not p:
        return jsonify({"error": "project not found"}), 404

    with get_db() as conn:
        layout = layout_for(conn, pid)
    groups = {k: [] for k in ("character", "location", "plot", "note", "other",
                               "voice", "reference", "psychology", "canon",
                               "rejected", "reader", "handoff")}
    chapters = []
    for el in els:
        tags = [t.strip().lower() for t in (el["tags"] or "").split(",")]
        if not layout["revision"] and el["kind"] == "plot" and "chapter" in tags:
            chapters.append(el)
        else:
            groups.setdefault(el["kind"], []).append(el)

    def block(title, items):
        if not items:
            return ""
        lines = [f"## {title}", ""]
        for el in items:
            tagline = f" _({el['tags']})_" if el["tags"] else ""
            status = el["status"] or "proposed"
            suffix = "" if "status" in layout.get("removed", []) else " — " + status
            lines.append(f"- **{el['name']}**{tagline}{suffix}")
            if el["body"]:
                lines.append(f"  {el['body']}".replace("\n", "\n  "))
            values = json.loads(el["custom_values"])
            for field in layout["fields"]:
                value = values.get(field["id"])
                if value:
                    lines.append(("  - **" + field["label"] + "** — " + value).replace("\n", "\n    "))
            lines.append("")
        return "\n".join(lines) + "\n"

    md = [f"# {p['name']} — story digest", ""]
    with get_db() as conn:
        genre = conn.execute("SELECT name,prompt FROM project_genres WHERE project_id=?", (pid,)).fetchone()
    if genre:
        md.extend(["## Genre preset · "+genre["name"], "", genre["prompt"], ""])
    if p["synopsis"]:
        md.append(f"_Premise:_ {p['synopsis']}\n")
    if layout["revision"]:
        md[0] = f"# {p['name']} — project digest"
        for item in layout["types"]:
            md.append(block(item["label"], groups.get(item["id"], [])))
        return Response("\n".join(md), mimetype="text/markdown; charset=utf-8")
    md.append("_Status key:_ **canonical** = established in the manuscript, "
              "later sessions must respect it · **approved** = explicitly "
              "accepted decision · **proposed** = brainstorming material.\n")
    md.append(block("Personae dramatis", groups["character"]))
    md.append(block("Character psychology", groups["psychology"]))
    md.append(block("Locations", groups["location"]))
    md.append(block("Voice DNA", groups["voice"]))
    md.append(block("Reference passages", groups["reference"]))
    md.append(block("Canon", groups["canon"]))
    md.append(block("Chapter summaries", chapters))
    md.append(block("Plot beats", groups["plot"]))
    md.append(block("Reader knowledge", groups["reader"]))
    md.append(block("Rejected ideas", groups["rejected"]))
    md.append(block("Session handoff", groups["handoff"]))
    md.append(block("Notes", groups["note"]))
    md.append(block("Other", groups["other"]))
    return Response("\n".join(md) if md else f"# {p['name']}\n",
                    mimetype="text/markdown; charset=utf-8")


# ---------------------------------------------------------------- backup/restore

BACKUP_HEADER = b"STORYVAULT01"
app.config["MAX_CONTENT_LENGTH"] = 256 * 1024 * 1024


def backup_key(password, salt):
    return hashlib.scrypt(password.encode(),salt=salt,n=131072,r=8,p=1,
                          maxmem=192*1024*1024,dklen=32).hex()


@app.post("/api/backup")
def backup():
    if not is_master(current_user()):
        return jsonify(error="master access required"), 403
    password = request.get_json().get("password")
    if not isinstance(password,str) or not 12 <= len(password) <= 1024:
        return jsonify(error="Use a backup password of 12 to 1024 characters."), 400
    salt = secrets.token_bytes(16)
    key = backup_key(password,salt)
    tmp = DB_PATH + ".backup"
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
        with get_db() as conn:
            conn.execute(f"""ATTACH DATABASE ? AS bk KEY "x'{key}'" """, (tmp,))
            conn.execute("SELECT sqlcipher_export('bk')")
            conn.execute("DETACH DATABASE bk")
        with open(tmp,"rb") as f:
            data = BACKUP_HEADER + salt + f.read()
        if len(data) > 255*1024*1024:
            return jsonify(error="Vault exceeds the 255 MiB portable backup limit."), 413
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
        return Response(data,mimetype="application/octet-stream",headers={
            "Content-Disposition": f'attachment; filename="storyvault-{stamp}.db"'})
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


@app.post("/api/import")
def import_backup():
    if not is_master(current_user()):
        return jsonify(error="master access required"), 403
    password = request.form.get("password") or ""
    file = request.files.get("file")
    if not password or not file:
        return jsonify(error="Select a backup and enter its password."), 400
    if file.stream.read(len(BACKUP_HEADER)) == BACKUP_HEADER:
        key = backup_key(password,file.stream.read(16))
    else:
        # Older password-protected SQLCipher backups did not have an envelope.
        file.stream.seek(0)
        key = hashlib.sha256(password.encode()).hexdigest()
    tmp = DB_PATH + ".import"
    conn = None
    try:
        file.save(tmp)
        conn = sqlite3.connect(tmp)
        conn.row_factory = sqlite3.Row
        conn.execute(f"""PRAGMA key = "x'{key}'" """)
        names = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if not {"projects","elements","users","sessions","perms"}.issubset(names):
            return jsonify(error="Not a complete Story Vault backup."), 400
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            return jsonify(error="Backup failed integrity checks."), 400
        if not conn.execute("SELECT id FROM users WHERE is_master=1").fetchone():
            return jsonify(error="Backup does not contain a master account."), 400
        conn.execute("DELETE FROM sessions")
        conn.commit()
        _encrypt_to(conn, _KEY)
        conn = None
        init_db()
        return jsonify(ok=True)
    except sqlite3.DatabaseError:
        return jsonify(error="Check the backup password and file."), 400
    finally:
        if conn is not None:
            conn.close()
        if os.path.exists(tmp):
            os.remove(tmp)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT, threaded=False)

import os, re, json, uuid, sqlite3, secrets, hashlib, hmac
from datetime import datetime, timezone
import tornado.ioloop
import tornado.web

# ---------------- config ----------------
BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
UPLOADS = os.path.join(DATA, "uploads")
PORT = int(os.environ.get("PORT", 2040))
ALLOWED_DOMAIN = os.environ.get("ALLOWED_DOMAIN", "").lower().lstrip("@")  # e.g. "sami.co.za"; empty = any email
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@sami.local").lower()
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "ballintill2040")
MAX_IMG_BYTES = 10 * 1024 * 1024
MAX_IMGS = 8
IMG_EXT = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
           ".gif": "image/gif", ".webp": "image/webp"}
STATUSES = ("open", "in_progress", "resolved", "closed")
PRIORITIES = ("low", "medium", "high", "urgent")
CATEGORIES = ("Hardware", "Software", "Network", "Account / Access", "Email", "Other")

os.makedirs(UPLOADS, exist_ok=True)

# ---------------- db ----------------
db = sqlite3.connect(os.path.join(DATA, "tickets.db"), check_same_thread=False, isolation_level=None)
db.row_factory = sqlite3.Row
db.executescript("""
PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL,
  pw TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user', created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tickets(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
  title TEXT NOT NULL, description TEXT NOT NULL, category TEXT NOT NULL,
  priority TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',
  created TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS attachments(
  id INTEGER PRIMARY KEY, ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
  orig TEXT, stored TEXT UNIQUE NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS comments(
  id INTEGER PRIMARY KEY, ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id), body TEXT NOT NULL, created TEXT NOT NULL);
""")

def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")

def hash_pw(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 200_000)
    return salt.hex() + "$" + dk.hex()

def check_pw(pw, stored):
    salt, dk = stored.split("$")
    return hmac.compare_digest(hash_pw(pw, bytes.fromhex(salt)).split("$")[1], dk)

if not db.execute("SELECT 1 FROM users WHERE role='admin'").fetchone():
    db.execute("INSERT INTO users(name,email,pw,role,created) VALUES(?,?,?,?,?)",
               ("IT Admin", ADMIN_EMAIL, hash_pw(ADMIN_PASSWORD), "admin", now()))
    print(f"[init] admin created: {ADMIN_EMAIL} / {ADMIN_PASSWORD}  (change via ADMIN_EMAIL / ADMIN_PASSWORD env vars before first run)")

def cookie_secret():
    p = os.path.join(DATA, "secret.key")
    if not os.path.exists(p):
        with open(p, "w") as f: f.write(secrets.token_hex(32))
    return open(p).read().strip()

# ---------------- handlers ----------------
class Base(tornado.web.RequestHandler):
    def get_current_user(self):
        uid = self.get_secure_cookie("uid")
        if not uid: return None
        r = db.execute("SELECT id,name,email,role FROM users WHERE id=?", (int(uid),)).fetchone()
        return dict(r) if r else None

    def send(self, obj, status=200):
        self.set_status(status)
        self.set_header("Content-Type", "application/json")
        self.finish(json.dumps(obj))

    def fail(self, msg, status=400): self.send({"error": msg}, status)

    def jbody(self):
        try: return json.loads(self.request.body or b"{}")
        except Exception: return {}

    def auth(self, admin=False):
        u = self.current_user
        if not u: self.fail("Not logged in", 401); return None
        if admin and u["role"] != "admin": self.fail("Admin only", 403); return None
        return u

    def login_as(self, uid):
        self.set_secure_cookie("uid", str(uid), httponly=True, samesite="Lax", expires_days=14)

def ticket_for(h, tid):
    """Return ticket row if current user may access it, else send error and return None."""
    u = h.auth()
    if not u: return None
    t = db.execute("""SELECT t.*, u.name AS author, u.email AS author_email FROM tickets t
                      JOIN users u ON u.id=t.user_id WHERE t.id=?""", (tid,)).fetchone()
    if not t: h.fail("Ticket not found", 404); return None
    if u["role"] != "admin" and t["user_id"] != u["id"]: h.fail("Forbidden", 403); return None
    return t

class Me(Base):
    def get(self): self.send({"user": self.current_user, "categories": CATEGORIES,
                              "priorities": PRIORITIES, "statuses": STATUSES})

class Register(Base):
    def post(self):
        b = self.jbody()
        name = (b.get("name") or "").strip(); email = (b.get("email") or "").strip().lower()
        pw = b.get("password") or ""
        if not name or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email): return self.fail("Valid name and email required")
        if ALLOWED_DOMAIN and not email.endswith("@" + ALLOWED_DOMAIN): return self.fail(f"Use your @{ALLOWED_DOMAIN} email")
        if len(pw) < 6: return self.fail("Password must be at least 6 characters")
        try:
            cur = db.execute("INSERT INTO users(name,email,pw,role,created) VALUES(?,?,?,?,?)",
                             (name, email, hash_pw(pw), "user", now()))
        except sqlite3.IntegrityError: return self.fail("Email already registered", 409)
        self.login_as(cur.lastrowid)
        self.send({"ok": True})

class Login(Base):
    def post(self):
        b = self.jbody()
        r = db.execute("SELECT * FROM users WHERE email=?", ((b.get("email") or "").strip().lower(),)).fetchone()
        if not r or not check_pw(b.get("password") or "", r["pw"]): return self.fail("Wrong email or password", 401)
        self.login_as(r["id"]); self.send({"ok": True})

class Logout(Base):
    def post(self): self.clear_cookie("uid"); self.send({"ok": True})

class Tickets(Base):
    def get(self):
        u = self.auth()
        if not u: return
        where, args = [], []
        if u["role"] != "admin": where.append("t.user_id=?"); args.append(u["id"])
        st = self.get_argument("status", "")
        if st in STATUSES: where.append("t.status=?"); args.append(st)
        elif st == "active": where.append("t.status IN ('open','in_progress')")
        q = self.get_argument("q", "").strip()
        if q:
            where.append("(t.title LIKE ? OR t.description LIKE ? OR u.name LIKE ? OR CAST(t.id AS TEXT)=?)")
            args += [f"%{q}%"] * 3 + [q.lstrip("#")]
        sql = f"""SELECT t.id,t.title,t.category,t.priority,t.status,t.created,t.updated,u.name AS author,
                  (SELECT COUNT(*) FROM attachments a WHERE a.ticket_id=t.id) AS images,
                  (SELECT COUNT(*) FROM comments c WHERE c.ticket_id=t.id) AS comments
                  FROM tickets t JOIN users u ON u.id=t.user_id
                  {'WHERE ' + ' AND '.join(where) if where else ''}
                  ORDER BY t.updated DESC LIMIT 500"""
        rows = [dict(r) for r in db.execute(sql, args)]
        counts = {r["status"]: r["n"] for r in db.execute(
            "SELECT status, COUNT(*) n FROM tickets" + ("" if u["role"] == "admin" else f" WHERE user_id={u['id']}") + " GROUP BY status")}
        self.send({"tickets": rows, "counts": counts})

    def post(self):
        u = self.auth()
        if not u: return
        title = self.get_body_argument("title", "").strip()
        desc = self.get_body_argument("description", "").strip()
        cat = self.get_body_argument("category", "Other")
        pri = self.get_body_argument("priority", "medium")
        if not title or not desc: return self.fail("Title and description are required")
        if cat not in CATEGORIES: cat = "Other"
        if pri not in PRIORITIES: pri = "medium"
        files = self.request.files.get("images", [])
        if len(files) > MAX_IMGS: return self.fail(f"Max {MAX_IMGS} images")
        saved = []
        for f in files:
            ext = os.path.splitext(f["filename"])[1].lower()
            if ext not in IMG_EXT: return self.fail(f"{f['filename']}: only png/jpg/gif/webp allowed")
            if len(f["body"]) > MAX_IMG_BYTES: return self.fail(f"{f['filename']} is over 10MB")
            saved.append((f["filename"], uuid.uuid4().hex + ext, f["body"]))
        ts = now()
        cur = db.execute("INSERT INTO tickets(user_id,title,description,category,priority,status,created,updated) VALUES(?,?,?,?,?,?,?,?)",
                         (u["id"], title[:200], desc[:10000], cat, pri, "open", ts, ts))
        for orig, stored, body in saved:
            with open(os.path.join(UPLOADS, stored), "wb") as fh: fh.write(body)
            db.execute("INSERT INTO attachments(ticket_id,orig,stored,created) VALUES(?,?,?,?)", (cur.lastrowid, orig, stored, ts))
        self.send({"id": cur.lastrowid}, 201)

class TicketDetail(Base):
    def get(self, tid):
        t = ticket_for(self, int(tid))
        if not t: return
        atts = [dict(r) for r in db.execute("SELECT id,orig,stored FROM attachments WHERE ticket_id=? ORDER BY id", (t["id"],))]
        coms = [dict(r) for r in db.execute("""SELECT c.id,c.body,c.created,u.name,u.role FROM comments c
                 JOIN users u ON u.id=c.user_id WHERE c.ticket_id=? ORDER BY c.id""", (t["id"],))]
        self.send({"ticket": dict(t), "attachments": atts, "comments": coms})

    def delete(self, tid):
        if not self.auth(admin=True): return
        tid = int(tid)
        if not db.execute("SELECT 1 FROM tickets WHERE id=?", (tid,)).fetchone(): return self.fail("Ticket not found", 404)
        for a in db.execute("SELECT stored FROM attachments WHERE ticket_id=?", (tid,)).fetchall():
            try: os.remove(os.path.join(UPLOADS, os.path.basename(a["stored"])))
            except FileNotFoundError: pass
        db.execute("DELETE FROM attachments WHERE ticket_id=?", (tid,))
        db.execute("DELETE FROM comments WHERE ticket_id=?", (tid,))
        db.execute("DELETE FROM tickets WHERE id=?", (tid,))
        self.send({"ok": True})

class TicketStatus(Base):
    def post(self, tid):
        t = ticket_for(self, int(tid))
        if not t: return
        u = self.current_user
        st = self.jbody().get("status")
        if st not in STATUSES: return self.fail("Bad status")
        if u["role"] != "admin" and st not in ("open", "closed"): return self.fail("Forbidden", 403)
        db.execute("UPDATE tickets SET status=?, updated=? WHERE id=?", (st, now(), t["id"]))
        self.send({"ok": True})

class TicketPriority(Base):
    def post(self, tid):
        if not self.auth(admin=True): return
        p = self.jbody().get("priority")
        if p not in PRIORITIES: return self.fail("Bad priority")
        db.execute("UPDATE tickets SET priority=?, updated=? WHERE id=?", (p, now(), int(tid)))
        self.send({"ok": True})

class TicketComment(Base):
    def post(self, tid):
        t = ticket_for(self, int(tid))
        if not t: return
        body = (self.jbody().get("body") or "").strip()
        if not body: return self.fail("Comment is empty")
        ts = now()
        db.execute("INSERT INTO comments(ticket_id,user_id,body,created) VALUES(?,?,?,?)", (t["id"], self.current_user["id"], body[:5000], ts))
        db.execute("UPDATE tickets SET updated=? WHERE id=?", (ts, t["id"]))
        self.send({"ok": True}, 201)

class File(Base):
    def get(self, name):
        u = self.auth()
        if not u: return
        a = db.execute("SELECT a.stored, t.user_id FROM attachments a JOIN tickets t ON t.id=a.ticket_id WHERE a.stored=?", (name,)).fetchone()
        if not a or (u["role"] != "admin" and a["user_id"] != u["id"]): return self.fail("Not found", 404)
        self.set_header("Content-Type", IMG_EXT.get(os.path.splitext(name)[1], "application/octet-stream"))
        self.set_header("X-Content-Type-Options", "nosniff")
        self.set_header("Cache-Control", "private, max-age=86400")
        with open(os.path.join(UPLOADS, os.path.basename(name)), "rb") as fh: self.finish(fh.read())

class Index(tornado.web.RequestHandler):
    def get(self):
        self.set_header("Cache-Control", "no-cache")
        with open(os.path.join(BASE, "static", "index.html"), "rb") as f: self.finish(f.read())

def make_app():
    return tornado.web.Application([
        (r"/", Index),
        (r"/api/me", Me), (r"/api/register", Register), (r"/api/login", Login), (r"/api/logout", Logout),
        (r"/api/tickets", Tickets),
        (r"/api/tickets/(\d+)", TicketDetail),
        (r"/api/tickets/(\d+)/status", TicketStatus),
        (r"/api/tickets/(\d+)/priority", TicketPriority),
        (r"/api/tickets/(\d+)/comments", TicketComment),
        (r"/files/([A-Za-z0-9_.-]+)", File),
        (r"/static/(.*)", tornado.web.StaticFileHandler, {"path": os.path.join(BASE, "static")}),
    ], cookie_secret=cookie_secret())

if __name__ == "__main__":
    make_app().listen(PORT, address="0.0.0.0", max_body_size=100 * 1024 * 1024)
    print(f"Helpdesk running on http://localhost:{PORT}")
    tornado.ioloop.IOLoop.current().start()

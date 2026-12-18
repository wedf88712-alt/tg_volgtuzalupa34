"""One running bot per database. All writes are transactional."""

import json
import os
import sqlite3
import time
import threading
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4


def dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class Store:
    def __init__(self, path, url=""):
        self.path = Path(path)
        self.url = url
        self.backend = "PostgreSQL" if url else "SQLite"
        self.lock = threading.RLock()
        self.conn = None

    @contextmanager
    def transaction(self):
        with self.lock:
            if self.conn is None or (self.url and self.conn.closed):
                if self.url:
                    import psycopg

                    self.conn = psycopg.connect(self.url, connect_timeout=7, autocommit=True)
                else:
                    self.conn = sqlite3.connect(
                        self.path / "bot.sqlite3", timeout=10, check_same_thread=False, isolation_level=None
                    )
                    self.conn.execute("PRAGMA journal_mode=WAL")
                    self.conn.execute("PRAGMA synchronous=FULL")
            conn = self.conn

            def query(sql, params=()):
                return conn.execute(sql.replace("?", "%s") if self.url else sql, params)

            try:
                query("BEGIN")
                yield query
                query("COMMIT")
            except BaseException:
                try:
                    query("ROLLBACK")
                except Exception:
                    conn.close()
                    self.conn = None
                raise

    def init(self):
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        marker = self.path / "active-storage"
        if marker.exists() and marker.read_text().strip() != self.backend:
            raise RuntimeError("Смена базы требует переноса данных. Проверьте BOT_DATABASE_URL.")
        with self.transaction() as q:
            q("CREATE TABLE IF NOT EXISTS profiles(uid TEXT PRIMARY KEY, body TEXT NOT NULL, alerts TEXT)")
            q("CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL)")
            q("CREATE TABLE IF NOT EXISTS audit(ts BIGINT, action TEXT)")
            q(
                "CREATE TABLE IF NOT EXISTS deliveries(campaign TEXT, uid TEXT, state TEXT, mid BIGINT, ts BIGINT, PRIMARY KEY(campaign,uid))"
            )
            q("CREATE INDEX IF NOT EXISTS pending ON deliveries(campaign,state,uid)")
            if not q("SELECT v FROM settings WHERE k='initialized'").fetchone():
                if marker.exists():
                    raise RuntimeError(
                        "База не найдена. Проверьте подключение или восстановите резервную копию."
                    )
                src = self.path / "users.json"
                if not src.exists():
                    src = Path(__file__).with_name("users.json")
                users = json.loads(src.read_text(encoding="utf-8-sig")) if src.exists() else {}
                if not isinstance(users, dict) or any(
                    not k.isdecimal() or not isinstance(v, dict) for k, v in users.items()
                ):
                    raise ValueError("Неверный формат users.json. Импорт отменён.")
                for uid, rec in users.items():
                    q("INSERT INTO profiles VALUES(?,?,?)", (uid, dump(rec), self.alert_data(rec)))
                if self.users_tx(q) != users:
                    raise RuntimeError("Проверка переноса не пройдена")
                q("INSERT INTO settings VALUES('initialized','1')")
            count = q("SELECT COUNT(*) FROM profiles").fetchone()[0]
        marker.write_text(self.backend)
        return count

    def users_tx(self, q):
        return {k: json.loads(v) for k, v in q("SELECT uid,body FROM profiles")}

    def users(self, uid=None):
        with self.transaction() as q:
            if uid is None:
                return self.users_tx(q)
            row = q("SELECT body FROM profiles WHERE uid=?", (str(uid),)).fetchone()
            return {str(uid): json.loads(row[0])} if row else {}

    @staticmethod
    def alert_data(rec):
        if not rec.get("chat_id") or rec.get("blocked") or rec.get("unreachable"):
            return None
        if not any(rec.get(k) for k in ("change_alerts", "lead_minutes", "send_time", "deadline_time")):
            return None
        fields = [
            "chat_id",
            "group",
            "subgroup",
            "change_alerts",
            "seen_revision",
            "lead_minutes",
            "send_time",
            "deadline_time",
            "sent_notifications",
        ]
        if rec.get("deadline_time"):
            fields.append("sem_notes")
        return dump({k: rec[k] for k in fields if k in rec})

    def subscribers(self):
        with self.transaction() as q:
            return {
                k: json.loads(v) for k, v in q("SELECT uid,alerts FROM profiles WHERE alerts IS NOT NULL")
            }

    def save(self, users):
        with self.transaction() as q:
            for uid, record in users.items():
                q(
                    "INSERT INTO profiles VALUES(?,?,?) ON CONFLICT(uid) DO UPDATE SET body=excluded.body, alerts=excluded.alerts",
                    (str(uid), dump(record), self.alert_data(record)),
                )

    def log(self, action):
        with self.transaction() as q:
            now = int(time.time())
            q("INSERT INTO audit VALUES(?,?)", (now, action))
            q("DELETE FROM audit WHERE ts<?", (now - 90 * 86400,))

    def history(self):
        with self.transaction() as q:
            return list(q("SELECT ts,action FROM audit ORDER BY ts DESC LIMIT 15"))

    def get(self, key):
        with self.transaction() as q:
            row = q("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
            return json.loads(row[0]) if row else {}

    def put(self, key, data):
        with self.transaction() as q:
            q("INSERT INTO settings VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, dump(data)))

    def start(self, state):
        with self.transaction() as q:
            # One immutable audience per confirmed draft.
            ids = state.pop("ids")
            with self.conn.cursor() if self.url else closing_cursor(self.conn) as cur:
                sql = "INSERT INTO deliveries VALUES(?,?,'queued',0,0)"
                cur.executemany(
                    sql.replace("?", "%s") if self.url else sql, [(state["id"], str(i)) for i in ids]
                )
            state.update(status="sending", total=len(ids), started=int(time.time()))
            q("UPDATE settings SET v=? WHERE k='cast'", (dump(state),))

    def pending(self, campaign, state, limit=15):
        with self.transaction() as q:
            return list(
                q(
                    "SELECT uid,mid FROM deliveries WHERE campaign=? AND state=? ORDER BY uid LIMIT ?",
                    (campaign, state, limit),
                )
            )

    def transition(self, campaign, uid, before, after, mid=None):
        with self.transaction() as q:
            return (
                q(
                    "UPDATE deliveries SET state=?,mid=COALESCE(?,mid),ts=? WHERE campaign=? AND uid=? AND state=?",
                    (after, mid, int(time.time()), campaign, str(uid), before),
                ).rowcount
                == 1
            )

    def counts(self, campaign):
        with self.transaction() as q:
            return dict(
                q("SELECT state,COUNT(*) FROM deliveries WHERE campaign=? GROUP BY state", (campaign,))
            )

    def backup(self, day):
        folder = self.path / "backups"
        folder.mkdir(exist_ok=True, mode=0o700)
        dest = folder / f"users-{day}.json"
        tmp = folder / (uuid4().hex + ".tmp")
        users = self.users()
        with open(tmp, "x", encoding="utf8") as f:
            os.chmod(tmp, 0o600)
            f.write(dump(users))
            f.flush()
            os.fsync(f.fileno())
        if json.loads(tmp.read_text(encoding="utf8")) != users:
            raise IOError("Ошибка проверки копии")
        os.replace(tmp, dest)
        for old in sorted(folder.glob("users-????-??-??.json"))[:-7]:
            old.unlink()
        with self.transaction() as q:
            q(
                "DELETE FROM deliveries WHERE ts>0 AND ts<? AND state NOT IN ('queued','deleting')",
                (int(time.time()) - 30 * 86400,),
            )
        return len(users)


@contextmanager
def closing_cursor(conn):
    cur = conn.cursor()
    try:
        yield cur
    finally:
        cur.close()

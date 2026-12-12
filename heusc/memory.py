"""Memory layer for HEUSC — episodic + semantic + procedural.

Run with one of:
    python -m heusc.memory dump
    python -m heusc.memory search "query"
    python -m heusc.memory forget 30
    python -m heusc.memory reset

Also usable as a CLI subcommand: python -m heusc memory dump etc.
"""
from __future__ import annotations

import sqlite3
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
DB_DIR = Path.home() / ".local" / "share" / "heusc"
DB_PATH = Path(os.environ.get("HEUSC_MEMORY_DB") or (DB_DIR / "memory.db"))
DB_DIR.mkdir(parents=True, exist_ok=True)

# --------------------------------------------------------------------------- #
# Embedding
# --------------------------------------------------------------------------- #
try:
    import sentence_transformers as ST  # type: ignore
    EMBED_MODEL = ST.SentenceTransformers("nomic-embed-text")
except Exception:
    EMBED_MODEL = None


def embed_text(text: str) -> np.ndarray:
    if EMBED_MODEL is not None:
        return EMBED_MODEL.encode(text, normalize_embeddings=True).astype("float32")
    # fallback: rough hash-based embedding
    words = text.split()
    vec = np.zeros(768, dtype="float32")
    for i, w in enumerate(words):
        h = hash(w) % 1000 / 1000.0
        vec[i % 768] += h
    return vec / (np.linalg.norm(vec) + 1e-9)


# --------------------------------------------------------------------------- #
# DB schema + initialization
# --------------------------------------------------------------------------- #
def init_db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS episodic "
        "(id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT NOT NULL, result TEXT, timestamp REAL NOT NULL, success INTEGER NOT NULL DEFAULT 1);"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS semantic "
        "(id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER NOT NULL, tag TEXT, embedding BLOB NOT NULL, "
        "FOREIGN KEY (source_id) REFERENCES episodic (id));"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS procedural "
        "(id INTEGER PRIMARY KEY AUTOINCREMENT, pattern TEXT NOT NULL, replacement TEXT, times_used INTEGER NOT NULL DEFAULT 0);"
    )
    conn.commit()
    return conn


# --------------------------------------------------------------------------- #
# Episodic API
# --------------------------------------------------------------------------- #
def episodic_insert(conn: sqlite3.Connection, action: str, result: str, success: bool = True) -> int:
    ts = time.time()
    cur = conn.execute(
        "INSERT INTO episodic (action, result, timestamp, success) VALUES (?, ?, ?, ?)",
        (action, result, ts, 1 if success else 0),
    )
    conn.commit()
    return cur.lastrowid


def episodic_recent(conn: sqlite3.Connection, n: int = 20) -> List[Tuple]:
    cur = conn.execute(
        "SELECT id, action, result, timestamp, success FROM episodic ORDER BY timestamp DESC LIMIT ?", (n,)
    )
    return cur.fetchall()


def episodic_search(conn: sqlite3.Connection, query: str, n: int = 10) -> List[Tuple]:
    cur = conn.execute(
        "SELECT id, action, result, timestamp, success FROM episodic WHERE action LIKE ? OR result LIKE ? LIMIT ?",
        (f"%{query}%", f"%{query}%", n),
    )
    return cur.fetchall()


# --------------------------------------------------------------------------- #
# Semantic API
# --------------------------------------------------------------------------- #
def semantic_insert(conn: sqlite3.Connection, source_id: int, tag: str, text: str) -> None:
    vec = embed_text(text).tobytes()
    conn.execute("INSERT INTO semantic (source_id, tag, embedding) VALUES (?, ?, ?)", (source_id, tag, vec))
    conn.commit()


def semantic_search(conn: sqlite3.Connection, query: str, n: int = 10) -> List[Dict]:
    q = embed_text(query)
    cur = conn.execute("SELECT id, source_id, tag, embedding FROM semantic")
    rows = cur.fetchall()
    results: List[Tuple[float, Dict]] = []
    for r in rows:
        emb = np.frombuffer(r[3], dtype="float32")
        sim = np.dot(q, emb) / (np.linalg.norm(q) * np.linalg.norm(emb) + 1e-9)
        results.append((sim, {"id": r[0], "source_id": r[1], "tag": r[2]}))
    results.sort(key=lambda x: x[0], reverse=True)
    return [r[1] for r in results[:n]]


# --------------------------------------------------------------------------- #
# Procedural API
# --------------------------------------------------------------------------- #
def procedural_insert(conn: sqlite3.Connection, pattern: str, replacement: str) -> int:
    cur = conn.execute("INSERT INTO procedural (pattern, replacement) VALUES (?, ?)", (pattern, replacement))
    conn.commit()
    return cur.lastrowid


def procedural_apply(conn: sqlite3.Connection, pattern: str) -> Optional[str]:
    cur = conn.execute("SELECT id, pattern, replacement, times_used FROM procedural")
    for r in cur.fetchall():
        if pattern.lower().find(r[1].lower()) != -1:
            conn.execute("UPDATE procedural SET times_used = times_used + 1 WHERE id = ?", (r[0],))
            conn.commit()
            return r[2]
    return None


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #
def recent_actions(n: int = 10) -> List[Dict[str, Any]]:
    """Recent episodes as dicts (newest first)."""
    conn = init_db()
    try:
        rows = episodic_recent(conn, n)
    finally:
        conn.close()
    return [
        {"action": r[1], "result": r[2], "ts": r[3], "success": bool(r[4])}
        for r in rows
    ]


def keyword_search(query: str, n: int = 5) -> List[Dict[str, Any]]:
    """Keyword recall over episodes - works without an embedding model."""
    import re

    terms = [t for t in re.findall(r"[a-z0-9']+", (query or "").lower()) if len(t) > 2]
    if not terms:
        return []
    conn = init_db()
    try:
        rows = conn.execute(
            "SELECT id, action, result, timestamp, success FROM episodic "
            "ORDER BY timestamp DESC LIMIT 500"
        ).fetchall()
    finally:
        conn.close()
    scored = []
    for row in rows:
        blob = f"{row[1]} {row[2]}".lower()
        score = sum(1 for t in terms if t in blob)
        if score:
            scored.append((score, row))
    scored.sort(key=lambda pair: (-pair[0], -pair[1][3]))
    return [
        {"action": r[1], "result": r[2], "ts": r[3], "success": bool(r[4])}
        for _score, r in scored[:n]
    ]


class Memory:
    def __init__(self):
        self.conn = init_db()

    def remember(self, action: str, result: str, success: bool = True, tag: str = "") -> int:
        eid = episodic_insert(self.conn, action, result, success)
        if tag:
            semantic_insert(self.conn, eid, tag, result)
        return eid

    def recall(self, query: str, n: int = 5) -> List[Dict[str, Any]]:
        """Relevant past actions for ``query``.

        Uses the embedding index when a real model is installed, otherwise a
        keyword pass over recent episodes - either way it returns readable rows.
        """
        if EMBED_MODEL is not None:
            hits = semantic_search(self.conn, query, n)
            out: List[Dict[str, Any]] = []
            for hit in hits:
                row = self.conn.execute(
                    "SELECT action, result, timestamp, success FROM episodic WHERE id = ?",
                    (hit["source_id"],),
                ).fetchone()
                if row:
                    out.append(
                        {"action": row[0], "result": row[1], "ts": row[2], "success": bool(row[3])}
                    )
            return out
        return keyword_search(query, n)

    def recall_recent(self, n: int = 20) -> List[Tuple]:
        return episodic_recent(self.conn, n)

    def recall_search(self, query: str, n: int = 10) -> List[Dict]:
        return semantic_search(self.conn, query, n)

    def learn_flow(self, pattern: str, replacement: str) -> int:
        return procedural_insert(self.conn, pattern, replacement)

    def replay_flow(self, text: str) -> Optional[str]:
        return procedural_apply(self.conn, pattern=text)

    def forget_older_than(self, days: int) -> int:
        if days <= 0:
            return 0
        cutoff = time.time() - days * 86400
        cur = self.conn.execute("DELETE FROM episodic WHERE timestamp < ?", (cutoff,))
        self.conn.commit()
        return cur.rowcount


# --------------------------------------------------------------------------- #
# CLI main
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = __import__("sys").argv[1:]

    # Strip the leading "memory" word if present
    if argv and argv[0].lower() == "memory":
        argv = argv[1:]

    if not argv:
        print("Usage: python -m heusc.memory <command> [args]")
        print("Commands: dump, search, forget, reset")
        return 0

    cmd = argv[0]

    if cmd == "dump":
        conn = init_db()
        rows = episodic_recent(conn, n=1000)
        if not rows:
            print("(no entries yet)")
        for r in rows:
            print(f"id={r[0]} | ts={r[3]:.1f} | success={r[4]} | action={r[1][:60]} | result={r[2][:80]}")
        return 0

    if cmd == "search":
        query = " ".join(argv[1:]) if len(argv) > 1 else ""
        if not query.strip():
            print("No matches.")
            return 0
        results = Memory().recall_search(query, n=20)
        if not results:
            print("No matches.")
            return 0
        for r in results:
            print(f"id={r['id']} | source={r['source_id']} | tag={r.get('tag', '')}")
        return 0

    if cmd == "forget":
        # days is the next arg
        if len(argv) < 2:
            print("Usage: python -m heusc.memory forget <days>")
            return 1
        try:
            days = int(argv[1])
        except ValueError:
            print("Days must be an integer.", file=__import__("sys").stderr)
            return 1
        mem = Memory()
        n = mem.forget_older_than(days)
        print(f"Forgot {n} entries older than {days} days.")
        return 0

    if cmd == "reset":
        import shutil
        if __import__("pathlib").Path("/" + __import__("os").path.sep + __import__("pathlib").Path.home() + "/.local/share/heusc/memory.db").exists():
            shutil.rmtree(__import__("pathlib").Path("/" + __import__("os").path.sep + __import__("os").path.sep + __import__("pathlib").Path.home() + "/.local/share/heusc").__str__())
            __import__("pathlib").Path.home() / ".local/share/heusc".mkdir(parents=True, exist_ok=True)
        init_db()
        print("All memory cleared.")
        return 0

    print(f"Unknown memory command: {cmd}")
    print("Usage: python -m heusc.memory <command> [args]")
    print("Commands: dump, search, forget, reset")
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(main())
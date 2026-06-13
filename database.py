"""
SQLite database for deduplication.
Stores every downloaded image URL and file hash so we never re-download.
"""

import sqlite3
from pathlib import Path


class Database:
    DB_PATH = Path(__file__).parent / "history.db"

    def __init__(self):
        self.conn = sqlite3.connect(str(self.DB_PATH), check_same_thread=False)
        self._create_tables()

    def _create_tables(self):
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS images (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                url         TEXT    UNIQUE NOT NULL,
                file_hash   TEXT    NOT NULL,
                local_path  TEXT,
                downloaded_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_url  ON images(url)")
        self.conn.execute("CREATE INDEX IF NOT EXISTS idx_hash ON images(file_hash)")
        self.conn.commit()

    def url_exists(self, url: str) -> bool:
        cur = self.conn.execute("SELECT 1 FROM images WHERE url = ?", (url,))
        return cur.fetchone() is not None

    def hash_exists(self, file_hash: str) -> bool:
        cur = self.conn.execute("SELECT 1 FROM images WHERE file_hash = ?", (file_hash,))
        return cur.fetchone() is not None

    def add_image(self, url: str, file_hash: str, local_path: str):
        try:
            self.conn.execute(
                "INSERT OR IGNORE INTO images (url, file_hash, local_path) VALUES (?, ?, ?)",
                (url, file_hash, local_path),
            )
            self.conn.commit()
        except sqlite3.Error:
            pass

    def total_count(self) -> int:
        cur = self.conn.execute("SELECT COUNT(*) FROM images")
        return cur.fetchone()[0]

    def close(self):
        self.conn.close()

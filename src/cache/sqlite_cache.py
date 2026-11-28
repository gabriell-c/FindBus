import json
import os
import sqlite3
import time
from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel

from src.core.models import TripSegment
from src.config import settings


class ScraperCache:
    """Simple SQLite cache for scraper results with TTL.

    Stores a list of ``TripSegment`` objects as JSON. Each entry is keyed by
    ``source``, ``origin``, ``destination`` and ``travel_date``. Expired entries are
    ignored and can be purged on read.
    """

    def __init__(self, ttl_hours: int, db_path: Optional[Path] = None):
        self.ttl_seconds = ttl_hours * 3600
        if db_path is not None:
            db_path = Path(db_path)
        elif Path(__file__).resolve().parent.parent.parent == Path(__file__).resolve().parent.parent.parent:
            # Default to data/scraper_cache.db in project root
            db_path = Path(__file__).resolve().parent.parent.parent / "data" / "scraper_cache.db"
        else:
            db_path = ":memory:"
        self.db_path = db_path
        self.conn = sqlite3.connect(self.db_path, detect_types=sqlite3.PARSE_DECLTYPES, check_same_thread=False)
        self._ensure_table()

    def _ensure_table(self):
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cache (
                source TEXT NOT NULL,
                origin TEXT NOT NULL,
                destination TEXT NOT NULL,
                travel_date TEXT NOT NULL,
                data TEXT NOT NULL,
                timestamp INTEGER NOT NULL,
                PRIMARY KEY (source, origin, destination, travel_date)
            )
            """
        )
        self.conn.commit()

    def _make_key(self, source: str, origin: str, destination: str, travel_date: str):
        return source, origin, destination, travel_date

    def get(self, source: str, origin: str, destination: str, travel_date: str) -> Optional[List[TripSegment]]:
        """Return cached ``TripSegment`` list if present and not expired.
        """
        now = int(time.time())
        cur = self.conn.execute(
            """
            SELECT data, timestamp FROM cache
            WHERE source = ? AND origin = ? AND destination = ? AND travel_date = ?
            """,
            (source, origin, destination, travel_date),
        )
        row = cur.fetchone()
        if not row:
            return None
        data_json, ts = row
        if ts + self.ttl_seconds < now:
            # expired – delete lazily
            self.conn.execute(
                "DELETE FROM cache WHERE source = ? AND origin = ? AND destination = ? AND travel_date = ?",
                (source, origin, destination, travel_date),
            )
            self.conn.commit()
            return None
        # deserialize
        dicts = json.loads(data_json)
        return [TripSegment.parse_obj(d) for d in dicts]

    def set(self, source: str, origin: str, destination: str, travel_date: str, trips: List[TripSegment]):
        """Store a list of ``TripSegment`` objects in the cache.
        """
        ts = int(time.time())
        data_json = json.dumps([t.model_dump() for t in trips], default=str)
        self.conn.execute(
            """
            INSERT OR REPLACE INTO cache (source, origin, destination, travel_date, data, timestamp)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (source, origin, destination, travel_date, data_json, ts),
        )
        self.conn.commit()

    def purge_expired(self):
        """Remove all entries whose TTL has passed.
        """
        cutoff = int(time.time()) - self.ttl_seconds
        self.conn.execute("DELETE FROM cache WHERE timestamp <= ?", (cutoff,))
        self.conn.commit()

    def close(self):
        self.conn.close()

# Global singleton used by the application
cache = ScraperCache(ttl_hours=settings.scraping.cache_ttl_hours)

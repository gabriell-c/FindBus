import json
import logging
import sqlite3
import time
from pathlib import Path

from pydantic import ValidationError

from src.core.models import TripSegment
from src.config import settings

log = logging.getLogger(__name__)


class ScraperCache:
    """Simple SQLite cache for scraper results with TTL.

    Stores a list of ``TripSegment`` objects as JSON. Each entry is keyed by
    ``source``, ``origin``, ``destination`` and ``travel_date``. Expired entries are
    ignored and can be purged on read.
    """

    def __init__(self, ttl_hours: int, db_path: Path | None = None):
        self.ttl_seconds = ttl_hours * 3600
        if db_path is None:
            # Caminho fixo do projeto: data/scraper_cache.db na raiz.
            # O cache nunca é :memory: — ele precisa sobreviver entre execuções.
            db_path = Path(__file__).resolve().parent.parent.parent / "data" / "scraper_cache.db"
        self.db_path = Path(db_path)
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

    def get(self, source: str, origin: str, destination: str, travel_date: str) -> list[TripSegment] | None:
        """Return cached ``TripSegment`` list if present and not expired.

        Linha corrompida (JSON inválido ou registro fora do schema) vira miss
        parcial: o registro ruim é descartado com log.warning e nunca propaga
        exceção para o chamador.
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
        try:
            dicts = json.loads(data_json)
        except json.JSONDecodeError:
            # Corrupção total da linha → trata a chave como miss.
            log.warning(
                "Linha de cache com JSON inválido descartada como miss: %s/%s/%s/%s",
                source, origin, destination, travel_date,
            )
            return None
        segments: list[TripSegment] = []
        for item in dicts:
            try:
                segments.append(TripSegment.model_validate(item))
            except ValidationError:
                log.warning(
                    "Registro de cache fora do schema descartado: %s/%s/%s/%s (registro: %r)",
                    source, origin, destination, travel_date, item,
                )
        return segments

    def has_fresh_entries(self, origin: str, destination: str, travel_date: str) -> bool:
        """Se HÁ pelo menos uma linha não expirada para a perna (qualquer fonte).

        Usado no fan-out de hubs do backend (PF-2/Q5): perna com linha
        válida → o re-run do safe_search vira cache hit (sem rede e sem
        slot de pacer); perna fria custa 2 x N buscas reais.
        """
        now = int(time.time())
        cur = self.conn.execute(
            """
            SELECT 1 FROM cache
            WHERE origin = ? AND destination = ? AND travel_date = ?
              AND timestamp + ? >= ?
            LIMIT 1
            """,
            (origin, destination, travel_date, self.ttl_seconds, now),
        )
        return cur.fetchone() is not None

    def set(self, source: str, origin: str, destination: str, travel_date: str, trips: list[TripSegment]):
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

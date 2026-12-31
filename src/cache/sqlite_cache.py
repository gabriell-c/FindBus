import json
import logging
import sqlite3
import threading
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

    Thread-safe: a single connection is shared across threads
    (``check_same_thread=False``), so every operation that touches it
    (``get``/``set``/``has_fresh_entries``/``purge_expired``) is serialized by
    a ``threading.Lock``. Sem sem lock, o SQLite levanta ``InterfaceError``
    em corrida inter-thread (reproduzível com ``ThreadPoolExecutor``).
    """

    def __init__(self, ttl_hours: int, db_path: Path | None = None):
        self.ttl_seconds = ttl_hours * 3600
        if db_path is None:
            # Caminho fixo do projeto: data/scraper_cache.db na raiz.
            # O cache nunca é :memory: — ele precisa sobreviver entre execuções.
            db_path = Path(__file__).resolve().parent.parent.parent / "data" / "scraper_cache.db"
        self.db_path = Path(db_path)
        self.conn = sqlite3.connect(self.db_path, detect_types=sqlite3.PARSE_DECLTYPES, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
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

    def get(self, source: str, origin: str, destination: str, travel_date: str) -> list[TripSegment] | None:
        """Return cached ``TripSegment`` list if present and not expired.

        Semântica de leitura (documentada):
        - linha inexistente/expirada → ``None`` (miss → re-scrape);
        - JSON totalmente inválido → a linha é DELETADA (idempotente, igual ao
          caminho de expiração) e ``None`` — nunca persiste até o TTL;
        - registro fora do schema → descartado com log.warning; se TODOS são
          inválidos, vira ``[]``, que o chamador trata como HIT vazio (não
          re-scrape por até o TTL) — cenários que só existem por adulteração
          manual, pois ``set()`` só escreve ``TripSegment`` válidos.
        """
        with self._lock:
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
                # Corrupção total da linha → DELETE e trata a chave como miss
                # (idempotente, como o caminho expirado acima): sem isso a
                # linha ruim persistiria até o TTL gerando warning a cada leitura.
                log.warning(
                    "Linha de cache com JSON inválido descartada e removida: %s/%s/%s/%s",
                    source, origin, destination, travel_date,
                )
                self.conn.execute(
                    "DELETE FROM cache WHERE source = ? AND origin = ? AND destination = ? AND travel_date = ?",
                    (source, origin, destination, travel_date),
                )
                self.conn.commit()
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

    def has_fresh_entries(
        self,
        origin: str,
        destination: str,
        travel_date: str,
        sources: list[str] | None = None,
    ) -> bool:
        """Se HÁ pelo menos uma linha não expirada para a perna.

        ``sources=None`` (default) → qualquer fonte; lista → restringe ao(s)
        source(s) efetivamente habilitado(s) (BE-5): com filtro de providers
        ativo no /api/search, perna fresca em fonte FORA do filtro não conta
        como "quente" — o re-run sairia de novo para a rede.

        Usado no fan-out de hubs do backend (PF-2/Q5): perna com linha
        válida → o re-run do safe_search vira cache hit (sem rede e sem
        slot de pacer); perna fria custa 2 x N buscas reais.
        """
        with self._lock:
            now = int(time.time())
            sql = """
                SELECT 1 FROM cache
                WHERE origin = ? AND destination = ? AND travel_date = ?
                  AND timestamp + ? >= ?
            """
            params: list[str | int] = [origin, destination, travel_date, self.ttl_seconds, now]
            if sources:
                sql += f" AND source IN ({','.join('?' for _ in sources)})"
                params.extend(sources)
            sql += " LIMIT 1"
            cur = self.conn.execute(sql, params)
            return cur.fetchone() is not None

    def set(self, source: str, origin: str, destination: str, travel_date: str, trips: list[TripSegment]):
        """Store a list of ``TripSegment`` objects in the cache.
        """
        with self._lock:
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
        """Remove all entries whose TTL has passed (chamador opcional — o
        caminho de ``get()`` já faz o DELETE lazy por chave; este é o
        varredura global para o tamanho do db).
        """
        with self._lock:
            cutoff = int(time.time()) - self.ttl_seconds
            self.conn.execute("DELETE FROM cache WHERE timestamp <= ?", (cutoff,))
            self.conn.commit()

    def close(self):
        with self._lock:
            self.conn.close()

# Global singleton used by the application
cache = ScraperCache(ttl_hours=settings.scraping.cache_ttl_hours)

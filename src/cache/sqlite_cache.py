import json
import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from src.core.models import TripSegment
from src.config import settings
from src import utc

log = logging.getLogger(__name__)

# 15: idade máxima das linhas de ``price_history`` (tabela append-only, mas
# com GC de idade — o wipe segue cobrindo a eliminação total). O hook roda
# no init do cache (``_ensure_table``) e na varredura global
# (``purge_expired``).
PRICE_HISTORY_MAX_AGE_DAYS = 365


class WatchConflict(RuntimeError):
    """T11 (QA C1): mover um watch (``upsert_watch`` com ``watch_id``) para um
    triplo (origem, destino, data) JÁ vigiado por OUTRO watch — a UNIQUE da
    tabela seria violada (sqlite3.IntegrityError → 500); em vez disso a
    camada levanta este erro com o id do dono (``other_watch_id``) para o
    endpoint responder 409 com mensagem clara."""

    def __init__(self, other_watch_id: int) -> None:
        super().__init__(f"watch {other_watch_id} já vigia esse triplo")
        self.other_watch_id = other_watch_id


class WatchCapExceeded(RuntimeError):
    """T11 (QA N3): INSERT de triplo NOVO com o teto global atingido — a
    verificação atômica (mesmo lock/transaction do upsert) garante que duas
    chamadas concorrentes não passem ambas no check-then-insert. ``max`` é
    o teto em vigor no momento do estouro."""

    def __init__(self, max_watches: int) -> None:
        super().__init__(f"teto de {max_watches} watches atingido")
        self.max_watches = max_watches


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

    T7: o MESMO arquivo guarda a tabela append-only ``price_history``
    (1 linha por scrape bem-sucedido — ``record_price_history``/
    ``price_history_since``), coberta pelo canal de eliminação do wipe.

    T11: e a tabela ``watches`` (alertas de preço — CRUD em
    ``list_watches``/``upsert_watch``/``delete_watch`` + leitura do último
    preço em ``last_price_for``), no MESMO arquivo por decisão: o canal de
    eliminação do wipe (``data/*.db``) cobre os três sem banco novo.

    Expiracy (UT-2): a coluna ``timestamp`` armazena **UTC-epoch em segundos
    (float unix)** — nunca datetime naive local. É independente do fuso da
    máquina e reproduzível em CI. DADOS LEGADO (linhas com epoch inteiro, o
    que o cache sempre gravou via ``int(time.time())``) continuam legíveis
    sem migração: int→float é exato e a comparação numérica é a mesma. Só a
    coluna/expiração mudou; a CHAVE (source/origin/destination/travel_date
    em isoformat) e a API pública (set/get/has_fresh_entries/purge_expired/
    close) NÃO mudaram.
    """

    def __init__(self, ttl_hours: int, db_path: Path | None = None):
        self.ttl_seconds = ttl_hours * 3600
        if db_path is None:
            # Caminho fixo do projeto: data/scraper_cache.db na raiz.
            # O cache nunca é :memory: — ele precisa sobreviver entre execuções.
            db_path = Path(__file__).resolve().parent.parent.parent / "data" / "scraper_cache.db"
        self.db_path = Path(db_path)
        self.conn = sqlite3.connect(self.db_path, detect_types=sqlite3.PARSE_DECLTYPES, check_same_thread=False)
        # 14: WAL + busy_timeout(5000). O projeto roda em pasta sincronizada
        # (OneDrive): no journal_mode legacy, CADA commit fsyncava o
        # rollback journal e os fsyncs serializavam as 32 threads de busca
        # (baseline: 2 commits por scrape — set() + record_price_history()).
        # Em WAL o escritor não trava o leitor, e o busy_timeout dá até
        # 5s para dois escritores reais se serializarem em vez de
        # levantar "database is locked". journal_mode persiste no arquivo;
        # busy_timeout é por conexão.
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self._lock = threading.Lock()
        with self._lock:
            self._ensure_table()

    def _ensure_table(self):
        # REAL (não INTEGER): a partir de UT-2 gravamos epoch em float
        # (fracção de segundo). Bancos antigos mantêm a coluna INTEGER —
        # SQLite aceita os dois (affinity NUMérica) e as comparações são as
        # mesmas; não há migração a fazer.
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cache (
                source TEXT NOT NULL,
                origin TEXT NOT NULL,
                destination TEXT NOT NULL,
                travel_date TEXT NOT NULL,
                data TEXT NOT NULL,
                timestamp REAL NOT NULL,
                PRIMARY KEY (source, origin, destination, travel_date)
            )
            """
        )
        # T7: histórico de preço local (append-only, 1 linha por scrape
        # bem-sucedido — ver record_price_history). VIVE neste mesmo
        # arquivo por decisão: o canal de eliminação do wipe (data/*.db)
        # já cobre os dois; sem segundo banco para manter.
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS price_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL,
                origin TEXT NOT NULL,
                destination TEXT NOT NULL,
                travel_date TEXT NOT NULL,
                ts REAL NOT NULL,
                min_price_brl REAL,
                avg_price_brl REAL,
                n_segments INTEGER NOT NULL
            )
            """
        )
        # Leitura do endpoint GET /api/prices/history (origin+destino+janela):
        # índice no mesmo eixo da WHERE.
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_price_history_lookup
            ON price_history (origin, destination, ts)
            """
        )
        # 15: has_fresh_entries consulta (origin, destination, travel_date)
        # SEM o prefixo source — o PK (source, origin, destination,
        # travel_date) não consegue liderar por essas colunas e cada perna
        # do fan-out de hubs pagava full-scan da tabela cache. O índice
        # dedicado acelera a checagem quente (fan-out + prime + watch
        # check --refresh).
        self.conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_cache_has_fresh
            ON cache (origin, destination, travel_date)
            """
        )
        # T11: watches de preço (alertas locais). 1 linha por
        # (origem, destino, data) — a UNIQUE garante o teto lógico de
        # "1 alerta por rota+data" (o teto GLOBAL de 10 vive no endpoint,
        # que conta com count_watches). Chaves = MESMAS do cache/price_history
        # (slugs canônicos do BaseScraper._cache_key).
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS watches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                origin TEXT NOT NULL,
                destination TEXT NOT NULL,
                travel_date TEXT NOT NULL,
                below_brl REAL NOT NULL,
                created_at REAL NOT NULL,
                UNIQUE (origin, destination, travel_date)
            )
            """
        )
        # 15: GC de idade da price_history já no INIT — banco herdado
        # (processo anterior, CI, e2e seed) não carrega histórico morto
        # por mais de 365 dias.
        self._gc_price_history()
        self.conn.commit()

    def _gc_price_history(self) -> None:
        """15: remove linhas de ``price_history`` com mais de
        ``PRICE_HISTORY_MAX_AGE_DAYS`` (365) — idade a partir do relógio
        central (UTC-epoch). Append-only continua (novas linhas seguem
        entrando via ``record_scrape``/``record_price_history``); este GC
        só encolhe a cauda. O canal de eliminação total continua sendo o
        ``findbus wipe``.

        Chamar SEMPRE sob ``self._lock`` (o init e a varredura global já
        estão — as duas entradas)."""
        cutoff = utc.agora_utc() - PRICE_HISTORY_MAX_AGE_DAYS * 86400
        self.conn.execute("DELETE FROM price_history WHERE ts < ?", (cutoff,))

    @staticmethod
    def _ts_to_float(ts) -> float | None:
        """Normaliza o timestamp da linha para float de epoch.

        Legado (int) e novo (float) convertem sem perda; qualquer valor
        não-numérico (linha adulterada/corrompida) → ``None`` = tratar a
        chave como miss/expirada (DELETE lazy, sem crash).
        """
        if isinstance(ts, bool) or not isinstance(ts, (int, float)):
            return None
        return float(ts)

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
            now = utc.agora_utc()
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
            data_json, ts_raw = row
            ts = self._ts_to_float(ts_raw)
            if ts is None or ts + self.ttl_seconds < now:
                # expirado OU timestamp ilegível (legado adulterado) – delete lazily
                if ts is None:
                    log.warning(
                        "Timestamp de cache ilegível tratado como expirado: %s/%s/%s/%s (valor: %r)",
                        source, origin, destination, travel_date, ts_raw,
                    )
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
            now = utc.agora_utc()
            sql = """
                SELECT 1 FROM cache
                WHERE origin = ? AND destination = ? AND travel_date = ?
                  AND CAST(timestamp AS REAL) + ? >= ?
            """
            params: list[str | int | float] = [origin, destination, travel_date, self.ttl_seconds, now]
            if sources:
                sql += f" AND source IN ({','.join('?' for _ in sources)})"
                params.extend(sources)
            sql += " LIMIT 1"
            cur = self.conn.execute(sql, params)
            return cur.fetchone() is not None

    def set(self, source: str, origin: str, destination: str, travel_date: str, trips: list[TripSegment]):
        """Store a list of ``TripSegment`` objects in the cache.

        Grava ``timestamp`` como **UTC-epoch float** (:func:`src.utc.agora_utc`)
        — expiração independente de fuso (UT-2).
        """
        with self._lock:
            ts = utc.agora_utc()
            data_json = json.dumps([t.model_dump() for t in trips], default=str)
            self.conn.execute(
                """
                INSERT OR REPLACE INTO cache (source, origin, destination, travel_date, data, timestamp)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (source, origin, destination, travel_date, data_json, ts),
            )
            self.conn.commit()

    def record_scrape(self, source: str, origin: str, destination: str,
                      travel_date: str, trips: list[TripSegment]) -> None:
        """14: 1 SCRAPE = 1 COMMIT — a linha de ``cache`` e a linha de
        ``price_history`` na MESMA transação (antes o pipeline fazia
        ``set()`` + ``record_price_history()`` separado = 2 commits por
        scrape, cada um com fsync próprio sob o lock global — no OneDrive
        os fsyncs serializavam as 32 threads de busca).

        Semântica:
        - ``trips`` vazio → nada é gravado (mesmo guard dos dois métodos
          separados — scrape sem oferta não envenena cache nem histórico);
        - falha de disco/DB degrada para warning (mesma postura de
          ``record_price_history`` — nunca quebra a busca; o resultado da
          busca segue de volta ao usuário, só perde a persistência local).

        ``set``/``record_price_history`` mantêm a semântica standalone
        (cada um com seu commit) p/ uso individual — só o caminho do
        pipeline do scraper (``BaseScraper._search_with_cache``) troca
        p/ este método.
        """
        if not trips:
            return
        prices = [t.price_brl for t in trips]
        try:
            with self._lock:
                ts = utc.agora_utc()
                data_json = json.dumps([t.model_dump() for t in trips], default=str)
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO cache (source, origin, destination, travel_date, data, timestamp)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (source, origin, destination, travel_date, data_json, ts),
                )
                self.conn.execute(
                    """
                    INSERT INTO price_history
                        (source, origin, destination, travel_date, ts,
                         min_price_brl, avg_price_brl, n_segments)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source, origin, destination, travel_date, ts,
                        min(prices), round(sum(prices) / len(prices), 2), len(prices),
                    ),
                )
                self.conn.commit()
        except sqlite3.Error as exc:
            log.warning(
                "record_scrape: falha ao gravar %s/%s/%s/%s (%s) — busca segue normalmente",
                source, origin, destination, travel_date, exc,
            )

    def record_price_history(self, source: str, origin: str, destination: str,
                            travel_date: str, trips: list[TripSegment]) -> None:
        """T7: apende 1 linha ao histórico de preço local, após scrape bem-sucedido.

        A linha agrega a coleta (``min_price_brl``/``avg_price_brl`` do lote e
        ``n_segments``) — não guarda trechos individuais. ``ts`` é UTC-epoch
        (relógio central, UT-2). As chaves são as MESMAS da ``set`` (slugs
        canônicos de ``BaseScraper._cache_key``).

        Postura documentada (o endpoint GET /api/prices/history repete):
        local (sem serviço externo), append-only, apagável via ``findbus wipe``
        (o wipe cobre ``data/*.db`` — este arquivo).

        NUNCA quebra a busca: falha de disco/DB degrada para warning (mesma
        filosofia da auditoria do stealth).
        """
        if not trips:
            return
        prices = [t.price_brl for t in trips]
        try:
            with self._lock:
                self.conn.execute(
                    """
                    INSERT INTO price_history
                        (source, origin, destination, travel_date, ts,
                         min_price_brl, avg_price_brl, n_segments)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source, origin, destination, travel_date, utc.agora_utc(),
                        min(prices), round(sum(prices) / len(prices), 2), len(prices),
                    ),
                )
                self.conn.commit()
        except sqlite3.Error as exc:
            log.warning(
                "price_history: falha ao registrar %s/%s/%s/%s (%s) — busca segue normalmente",
                source, origin, destination, travel_date, exc,
            )

    def price_history_since(self, origin: str, destination: str, since_ts: float) -> list[dict[str, Any]]:
        """T7: linhas do histórico de preço de uma perna, ``ts >= since_ts``
        (mais antigo → mais novo). Mesmas chaves de ``record_price_history``."""
        with self._lock:
            cur = self.conn.execute(
                """
                SELECT source, origin, destination, travel_date, ts,
                       min_price_brl, avg_price_brl, n_segments
                FROM price_history
                WHERE origin = ? AND destination = ? AND ts >= ?
                ORDER BY ts, id
                """,
                (origin, destination, since_ts),
            )
            return [
                {
                    "source": row[0],
                    "origin": row[1],
                    "destination": row[2],
                    "travel_date": row[3],
                    "ts": row[4],
                    "min_price_brl": row[5],
                    "avg_price_brl": row[6],
                    "n_segments": row[7],
                }
                for row in cur.fetchall()
            ]

    # T11 -----------------------------------------------------------------
    # CRUD de watches de preço (tabela `watches` do MESMO arquivo — ver
    # _ensure_table). O endpoint GET/POST/DELETE /api/watches consome tudo
    # aqui; a política (teto de 10, upsert por triplo, 409/404) vive no
    # backend, não no cache.

    def list_watches(self) -> list[dict[str, Any]]:
        """T11: todos os watches (id, origens canônicas, data, limiar, criado_em)."""
        with self._lock:
            cur = self.conn.execute(
                """
                SELECT id, origin, destination, travel_date, below_brl, created_at
                FROM watches ORDER BY id
                """
            )
            return [
                {
                    "id": row[0],
                    "origin": row[1],
                    "destination": row[2],
                    "travel_date": row[3],
                    "below_brl": row[4],
                    "created_at": row[5],
                }
                for row in cur.fetchall()
            ]

    def count_watches(self) -> int:
        """T11: total de watches vigiados (o endpoint aplica o teto de 10)."""
        with self._lock:
            row = self.conn.execute("SELECT COUNT(*) FROM watches").fetchone()
            return int(row[0]) if row else 0

    def watch_exists(self, origin: str, destination: str, travel_date: str) -> bool:
        """T11: o triplo (origem, destino, data) já é vigiado? (upsert sem
        estourar o teto global)."""
        with self._lock:
            row = self.conn.execute(
                "SELECT 1 FROM watches WHERE origin = ? AND destination = ? AND travel_date = ? LIMIT 1",
                (origin, destination, travel_date),
            ).fetchone()
            return row is not None

    def upsert_watch(
        self,
        *,
        origin: str,
        destination: str,
        travel_date: str,
        below_brl: float,
        created_at: float,
        watch_id: int | None = None,
        max_watches: int | None = None,
    ) -> tuple[int, bool] | None:
        """T11: cria ou atualiza um watch.

        - ``watch_id`` presente → UPDATE dessa linha; id inexistente →
          ``None`` (o endpoint vira 404);
        - UPDATE que levaria o triplo p/ um já vigiado por OUTRO watch →
          ``WatchConflict`` com o id do dono (o endpoint vira 409 — QA C1:
          antes era sqlite3.IntegrityError não-tratada → 500);
        - sem id → upsert ATÔMICO no triplo (QA N3): INSERT novo OU UPDATE
          do ``below_brl`` em UMA instrução SQLite (``ON CONFLICT``) — duas
          chamadas concorrentes no mesmo triplo resolvem sem IntegrityError;
        - ``max_watches`` (N3): teto GLOBAL verificado NO MESMO lock/
          transaction do INSERT (não em check-then-insert separado): triplo
          NOVO com o teto atingido → ``WatchCapExceeded``; UPDATE de triplo
          já vigiado NUNCA estoura o teto.

        Devolve ``(watch_id, was_insert)``. ``created_at`` (UTC-epoch) só é
        usado no INSERT de verdade.
        """
        with self._lock:
            if watch_id is not None:
                owner = self.conn.execute(
                    """
                    SELECT id FROM watches
                    WHERE origin = ? AND destination = ? AND travel_date = ?
                      AND id != ? LIMIT 1
                    """,
                    (origin, destination, travel_date, watch_id),
                ).fetchone()
                if owner:
                    raise WatchConflict(owner[0])
                cur = self.conn.execute(
                    """
                    UPDATE watches
                    SET origin = ?, destination = ?, travel_date = ?, below_brl = ?
                    WHERE id = ?
                    """,
                    (origin, destination, travel_date, below_brl, watch_id),
                )
                self.conn.commit()
                if cur.rowcount == 0:
                    return None
                return watch_id, False
            is_new = self.conn.execute(
                "SELECT 1 FROM watches WHERE origin = ? AND destination = ? AND travel_date = ? LIMIT 1",
                (origin, destination, travel_date),
            ).fetchone() is None
            if is_new and max_watches is not None:
                count = self.conn.execute("SELECT COUNT(*) FROM watches").fetchone()[0]
                if count >= max_watches:
                    raise WatchCapExceeded(max_watches)
            cur = self.conn.execute(
                """
                INSERT INTO watches (origin, destination, travel_date, below_brl, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(origin, destination, travel_date) DO UPDATE
                    SET below_brl = excluded.below_brl
                """,
                (origin, destination, travel_date, below_brl, created_at),
            )
            self.conn.commit()
            if is_new:
                return int(cur.lastrowid), True
            row = self.conn.execute(
                "SELECT id FROM watches WHERE origin = ? AND destination = ? AND travel_date = ?",
                (origin, destination, travel_date),
            ).fetchone()
            return int(row[0]), False

    def delete_watch(self, watch_id: int) -> bool:
        """T11: remove o watch por id. Devolve True quando a linha existia."""
        with self._lock:
            cur = self.conn.execute("DELETE FROM watches WHERE id = ?", (watch_id,))
            self.conn.commit()
            return cur.rowcount > 0

    def last_price_for(self, origin: str, destination: str, travel_date: str) -> float | None:
        """T11: último preço conhecido da perna+data = ``min_price_brl`` da
        linha MAIS RECENTE de ``price_history`` (qualquer fonte; desempate por
        ``id`` quando dois ts empatam). Sem linhas → ``None`` (honesto: a
        coleta local ainda não viu essa perna/data)."""
        with self._lock:
            row = self.conn.execute(
                """
                SELECT min_price_brl FROM price_history
                WHERE origin = ? AND destination = ? AND travel_date = ?
                ORDER BY ts DESC, id DESC LIMIT 1
                """,
                (origin, destination, travel_date),
            ).fetchone()
            if row is None or row[0] is None:
                return None
            return float(row[0])

    def purge_expired(self):
        """Remove all entries whose TTL has passed (chamada opcional — o
        caminho de ``get()`` já faz o DELETE lazy por chave; esta é a
        varredura global para o tamanho do db).

        15: a varredura global também encolhe a cauda de ``price_history``
        (GC de 365 dias, :meth:`_gc_price_history`) — um único commit."""
        with self._lock:
            cutoff = utc.agora_utc() - self.ttl_seconds
            # CAST defensivo: linha com timestamp ilegível (adulteração) →
            # 0.0 → sempre "expirada" e sai da varredura global.
            self.conn.execute(
                "DELETE FROM cache WHERE CAST(timestamp AS REAL) <= ?",
                (cutoff,),
            )
            self._gc_price_history()
            self.conn.commit()

    def close(self):
        with self._lock:
            self.conn.close()

# Global singleton used by the application
cache = ScraperCache(ttl_hours=settings.scraping.cache_ttl_hours)

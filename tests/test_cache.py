import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from src.cache.sqlite_cache import ScraperCache
from src.core.models import TripSegment, City


def make_trip():
    # TripSegment com campos reais: 60 min de duração via departure/arrival
    # (duration_minutes é computed field — não se "passa" via kwarg).
    origin = City(id=1, name="A", state="ST", latitude=0.0, longitude=0.0, slug_clickbus=None, slug_buser=None, slug_flixbus=None, aliases=[])
    destination = City(id=2, name="B", state="ST", latitude=1.0, longitude=1.0, slug_clickbus=None, slug_buser=None, slug_flixbus=None, aliases=[])
    departure = datetime(2026, 9, 12, 8, 0)
    return TripSegment(
        origin_city=origin,
        destination_city=destination,
        departure=departure,
        arrival=departure + timedelta(minutes=60),
        price_brl=10.0,
        bus_company="TestCo",
        source="test",
    )


def test_cache_set_and_get(tmp_path):
    db_path = tmp_path / "test_cache.db"
    cache = ScraperCache(ttl_hours=1, db_path=db_path)
    trips = [make_trip()]
    cache.set("test", "A", "B", "2026-09-12", trips)
    retrieved = cache.get("test", "A", "B", "2026-09-12")
    assert retrieved is not None
    assert len(retrieved) == 1
    assert retrieved[0].price_brl == 10.0
    # O "60 min" agora existe de verdade: veio de departure/arrival reais.
    assert retrieved[0].duration_minutes == 60.0
    cache.close()


def test_cache_expiration(tmp_path):
    db_path = tmp_path / "test_cache.db"
    cache = ScraperCache(ttl_hours=0, db_path=db_path)  # immediate expiration
    trips = [make_trip()]
    cache.set("test", "A", "B", "2026-09-12", trips)
    # wait a bit to ensure timestamp passes TTL
    time.sleep(1)
    retrieved = cache.get("test", "A", "B", "2026-09-12")
    assert retrieved is None
    cache.close()


def test_cache_get_drops_corrupted_row(tmp_path):
    """Linha corrompida (registro fora do schema) vira miss parcial: get devolve []."""
    db_path = tmp_path / "corrupt_cache.db"
    cache = ScraperCache(ttl_hours=1, db_path=db_path)
    cache.set("test", "A", "B", "2026-09-12", [make_trip()])
    # Corrói a linha gravada direto no SQLite (simula schema antigo/corrupta).
    cache.conn.execute(
        "UPDATE cache SET data = ? WHERE source = ?",
        ('[{"corrupted": true}]', "test"),
    )
    cache.conn.commit()
    retrieved = cache.get("test", "A", "B", "2026-09-12")
    assert retrieved == []
    cache.close()


def test_cache_get_keeps_valid_and_drops_corrupted_records(tmp_path):
    """Registro ruim no meio da lista é descartado; os válidos voltam."""
    db_path = tmp_path / "mixed_cache.db"
    cache = ScraperCache(ttl_hours=1, db_path=db_path)
    trips = [make_trip(), make_trip()]
    cache.set("test", "A", "B", "2026-09-12", trips)
    row = cache.conn.execute(
        "SELECT data FROM cache WHERE source = ?", ("test",)
    ).fetchone()
    dicts = json.loads(row[0])
    dicts.append({"corrupted": True})
    cache.conn.execute(
        "UPDATE cache SET data = ? WHERE source = ?",
        (json.dumps(dicts), "test"),
    )
    cache.conn.commit()
    retrieved = cache.get("test", "A", "B", "2026-09-12")
    assert len(retrieved) == 2
    assert all(seg.price_brl == 10.0 for seg in retrieved)
    cache.close()


# ---------------------------------------------------------------------------
# CORE-P1: singleton de SQLite sem lock — corrida inter-thread (regressão)
# ---------------------------------------------------------------------------

def test_cache_concurrent_threads_no_interfaceerror(tmp_path):
    """8 threads fazem set/get/has_fresh_entries/purge simultâneas no MESMO
    ScraperCache (mesma conexão check_same_thread=False). Sem o lock, o
    SQLite levanta ``InterfaceError`` em corrida (reproduzível no smoke do
    auditor, 3/3). Aqui: zero exceção + valor final consistente."""
    db_path = tmp_path / "concurrent_cache.db"
    cache = ScraperCache(ttl_hours=6, db_path=db_path)
    errors: list[BaseException] = []

    def worker(tid: int):
        try:
            for i in range(50):
                key = f"A{tid % 4}"
                cache.set("src", key, "B", "2026-09-12", [make_trip()])
                got = cache.get("src", key, "B", "2026-09-12")
                assert got is None or got == [] or isinstance(got, list)
                cache.has_fresh_entries(key, "B", "2026-09-12")
                if i % 25 == 0:
                    cache.purge_expired()
        except BaseException as e:
            errors.append(e)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(worker, tid) for tid in range(8)]
        for f in futures:
            f.result()

    assert not errors, f"exceções em corrida: {errors}"
    # após a corrida, a conexão segue usável (não quebrou em InterfaceError)
    cache.set("src", "A0", "B", "2026-09-12", [make_trip()])
    assert cache.get("src", "A0", "B", "2026-09-12")
    cache.close()


# ---------------------------------------------------------------------------
# CORE-P7: linha corrompida TOTAL (JSON inválido) é removida, não persiste
# ---------------------------------------------------------------------------

def test_cache_get_deletes_totally_corrupted_row(tmp_path):
    """JSON inválido → DELETE da linha (idempotente, igual ao caminho de
    expiração). Antes a linha persistia até o TTL gerando warning a cada
    leitura; agora sai na primeira leitura. O registro fora do schema
    (JSON válido, schema inválido) continua virando [] — hit vazio."""
    db_path = tmp_path / "totally_corrupt.db"
    cache = ScraperCache(ttl_hours=1, db_path=db_path)
    cache.set("test", "A", "B", "2026-09-12", [make_trip()])
    # Corrói a linha com JSON literalmente inválido
    cache.conn.execute(
        "UPDATE cache SET data = ? WHERE source = ?",
        ("{not-valid-json", "test"),
    )
    cache.conn.commit()
    retrieved = cache.get("test", "A", "B", "2026-09-12")
    assert retrieved is None  # miss (JSON inválido)
    # a linha corrompida foi removida — não persiste até o TTL
    remaining = cache.conn.execute(
        "SELECT COUNT(*) FROM cache WHERE source = ?", ("test",)
    ).fetchone()[0]
    assert remaining == 0
    cache.close()


# ---------------------------------------------------------------------------
# BE-5: has_fresh_entries respeita o filtro de source(s)
# ---------------------------------------------------------------------------

def test_has_fresh_entries_respects_sources_filter(tmp_path):
    """Com ``sources`` ativo, perna fresca em fonte FORA da lista NÃO conta
    como quente. Sem ``sources`` (None) = qualquer fonte (comportamento
    antigo preservado)."""
    db_path = tmp_path / "sources_cache.db"
    cache = ScraperCache(ttl_hours=6, db_path=db_path)
    trips = [make_trip()]
    cache.set("clickbus", "A", "B", "2026-09-12", trips)
    # linha do clickbus existe e é fresca:
    assert cache.has_fresh_entries("A", "B", "2026-09-12") is True
    # restringindo a buser → a linha do clickbus NÃO conta:
    assert cache.has_fresh_entries("A", "B", "2026-09-12", sources=["buser"]) is False
    # restringindo a clickbus → conta:
    assert cache.has_fresh_entries("A", "B", "2026-09-12", sources=["clickbus"]) is True
    cache.set("buser", "A", "B", "2026-09-12", trips)
    # filtro com as duas → ainda quente:
    assert cache.has_fresh_entries("A", "B", "2026-09-12", sources=["buser", "clickbus"]) is True
    cache.close()


# ---------------------------------------------------------------------------
# 14: WAL + busy_timeout + 1 commit por scrape (record_scrape)
# ---------------------------------------------------------------------------

def test_wal_journal_mode_and_busy_timeout(tmp_path):
    """14: a conexão do cache abre em ``journal_mode=WAL`` e com
    ``busy_timeout(5000)`` — os fsyncs de commit deixam de serializar as
    32 threads de busca na pasta sincronizada (OneDrive)."""
    cache = ScraperCache(ttl_hours=1, db_path=tmp_path / "wal.db")
    assert cache.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert cache.conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    cache.close()


def test_record_scrape_single_commit(tmp_path):
    """14: um scrape (linha de cache + linha de price_history) sai em UMA
    transação/COMMIT — o caminho antigo (set + record_price_history) era
    2 commits por scrape. O trace do SQLite expõe as COMMITs implícitas."""
    cache = ScraperCache(ttl_hours=1, db_path=tmp_path / "one_commit.db")
    traced: list[str] = []
    cache.conn.set_trace_callback(lambda sql: traced.append(sql.strip().upper()))

    cache.record_scrape("test", "A", "B", "2026-09-12", [make_trip()])
    n_commits = traced.count("COMMIT")
    n_inserts = sum(1 for s in traced if s.startswith("INSERT"))
    assert n_commits == 1, f"esperado 1 COMMIT por scrape, vieram {traced}"
    assert n_inserts == 2  # linha de cache + linha de price_history

    # as duas linhas saíram de fato (cache + price_history):
    assert cache.get("test", "A", "B", "2026-09-12") is not None
    rows = cache.conn.execute(
        "SELECT COUNT(*), MIN(min_price_brl) FROM price_history"
    ).fetchone()
    assert rows == (1, 10.0)

    # scrape VAZIO não grava nada (mesmo guard dos métodos separados):
    traced.clear()
    cache.record_scrape("test", "A", "B", "2026-09-12", [])
    assert "COMMIT" not in traced and not any(s.startswith("INSERT") for s in traced)
    cache.close()


def test_record_scrape_degrades_to_warning_on_db_error(tmp_path, monkeypatch):
    """Falha de disco/DB degrada p/ warning (postura documentada) — a busca
    segue sem quebrar (não propaga exceção)."""
    import sqlite3

    cache = ScraperCache(ttl_hours=1, db_path=tmp_path / "fail.db")

    class _BrokenConn:
        """Wrapper: ``execute`` quebra, resto delega (Connection do C não
        aceita atributo de instância — monkeypatch p/ um wrapper próprio)."""

        def __init__(self, real):
            object.__setattr__(self, "_real", real)

        def __getattr__(self, name):
            return getattr(self.__dict__["_real"], name)

        def execute(self, *args, **kwargs):
            raise sqlite3.OperationalError("disk full (hermetic)")

    monkeypatch.setattr(cache, "conn", _BrokenConn(cache.conn))
    cache.record_scrape("test", "A", "B", "2026-09-12", [make_trip()])  # não levanta
    cache.close()


def test_record_scrape_two_threads_smoke(tmp_path):
    """14 (smoke de concorrencia p/ WAL): 2 threads fazem set/get/
    has_fresh_entries/record_scrape simultâneas no MESMO ScraperCache
    (conexão check_same_thread=False + WAL + busy_timeout) — zero exceção,
    os valores das duas threads ficam visíveis ao final."""
    db_path = tmp_path / "wal_concurrent.db"
    cache = ScraperCache(ttl_hours=6, db_path=db_path)
    errors: list[BaseException] = []

    def worker(tid: int):
        try:
            for _ in range(25):
                key = f"A{tid}"
                cache.record_scrape("src", key, "B", "2026-09-12", [make_trip()])
                got = cache.get("src", key, "B", "2026-09-12")
                assert got is None or isinstance(got, list)
                cache.has_fresh_entries(key, "B", "2026-09-12")
        except BaseException as e:
            errors.append(e)

    threads = [
        threading.Thread(target=worker, args=(0,)),
        threading.Thread(target=worker, args=(1,)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"exceções em corrida: {errors}"
    assert cache.has_fresh_entries("A0", "B", "2026-09-12", sources=["src"])
    assert cache.has_fresh_entries("A1", "B", "2026-09-12", sources=["src"])
    # as duas threads escreveram na mesma PK (source, A0/A1, ...) — mas cada
    # thread tem key própria: A0 e A1 existem no cache:
    for key in ("A0", "A1"):
        assert cache.conn.execute(
            "SELECT 1 FROM cache WHERE source = ? AND origin = ? AND destination = ?",
            ("src", key, "B"),
        ).fetchone() is not None
    cache.close()


# ---------------------------------------------------------------------------
# 15: GC de idade (365d) da price_history + índice do has_fresh_entries
# ---------------------------------------------------------------------------

def _insert_price_history_row(cache, ts: float) -> None:
    cache.conn.execute(
        "INSERT INTO price_history "
        "(source, origin, destination, travel_date, ts, min_price_brl, avg_price_brl, n_segments) "
        "VALUES (?, ?, ?, ?, ?, 100.0, 100.0, 1)",
        ("src", "A", "B", "2026-09-12", ts),
    )
    cache.conn.commit()


def test_price_history_gc_keeps_recent_purges_old(tmp_path):
    """15: GC de 365 dias — linha antiga (400d) sai na varredura global
    (``purge_expired``), a recente fica. Append-only continua (novas
    seguem entrando)."""
    from src import utc

    db_path = tmp_path / "gc.db"
    cache = ScraperCache(ttl_hours=1, db_path=db_path)
    now = utc.agora_utc()
    _insert_price_history_row(cache, now - 400 * 86400)   # 400 dias → sai
    _insert_price_history_row(cache, now - 364 * 86400)   # 364 dias → fica
    cache.purge_expired()
    ages_days = [
        (now - ts) / 86400 for (ts,) in cache.conn.execute(
            "SELECT ts FROM price_history"
        ).fetchall()
    ]
    assert len(ages_days) == 1
    assert 360 <= ages_days[0] <= 365
    # append-only intacto: nova linha continua entrando:
    cache.record_scrape("src", "A", "B", "2026-09-12", [make_trip()])
    assert cache.conn.execute("SELECT COUNT(*) FROM price_history").fetchone()[0] == 2
    cache.close()


def test_price_history_gc_runs_on_init(tmp_path):
    """15: o GC de 365 dias roda já no INIT — banco herdado (processo
    anterior, CI) não carrega cauda morta."""
    import sqlite3
    from src import utc

    db_path = tmp_path / "gc_init.db"
    now = utc.agora_utc()
    raw = sqlite3.connect(db_path)
    raw.execute("CREATE TABLE IF NOT EXISTS price_history ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, "
                "origin TEXT NOT NULL, destination TEXT NOT NULL, "
                "travel_date TEXT NOT NULL, ts REAL NOT NULL, "
                "min_price_brl REAL, avg_price_brl REAL, n_segments INTEGER NOT NULL)")
    raw.execute("INSERT INTO price_history "
                "(source, origin, destination, travel_date, ts, min_price_brl, avg_price_brl, n_segments) "
                "VALUES ('s','o','d','2026-01-01', ?, 1.0, 1.0, 1)",
                (now - 400 * 86400,))
    raw.execute("INSERT INTO price_history "
                "(source, origin, destination, travel_date, ts, min_price_brl, avg_price_brl, n_segments) "
                "VALUES ('s','o','d','2026-01-01', ?, 1.0, 1.0, 1)",
                (now - 100 * 86400,))
    raw.commit()
    raw.close()

    cache = ScraperCache(ttl_hours=1, db_path=db_path)  # init roda o GC
    rows = cache.conn.execute("SELECT ts FROM price_history").fetchall()
    assert len(rows) == 1
    assert (now - rows[0][0]) / 86400 <= 101  # a de 100 dias ficou
    cache.close()


def test_has_fresh_index_created(tmp_path):
    """15: índice dedicado (origin, destination, travel_date) existe —
    o PK (source, origin, ...) não lidera por essas colunas."""
    cache = ScraperCache(ttl_hours=1, db_path=tmp_path / "idx.db")
    names = {
        row[0] for row in cache.conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        ).fetchall()
    }
    assert "idx_cache_has_fresh" in names
    # EXPLAIN confirma que o índice é usável para a WHERE do has_fresh:
    plan = " ".join(
        row[3] for row in cache.conn.execute(
            "EXPLAIN QUERY PLAN "
            "SELECT 1 FROM cache WHERE origin = ? AND destination = ? "
            "AND travel_date = ? LIMIT 1",
            ("A", "B", "2026-09-12"),
        ).fetchall()
    )
    assert "idx_cache_has_fresh" in plan
    cache.close()

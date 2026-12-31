import json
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

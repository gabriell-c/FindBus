"""UT-1/UT-2: expiração do cache em UTC-epoch (float unix) — evidências.

Três propriedades, conforme o escopo:
(a) o fuso horário da máquina NÃO altera o resultado de set/get/purge
    (a lógica é pura em epoch; mudar o TZ do processo entre as operações
    não muda nada — e, por ``src.utc``, o "hoje" de calendário fica
    isolado num único ponto);
(b) o TTL expira na fronteira exata do epoch (``ts + ttl == now`` ainda é
    fresco; um instante depois, expirou);
(c) legado sem crash: linha antiga com epoch inteiro (o formato que o cache
    sempre gravou: ``int(time.time())``) lê como HIT se fresca, MISS se
    expirada; timestamp ilegível (adulteração) vira MISS com remoção —
    nunca exceção.
"""

import os
import time
from datetime import date, datetime, timedelta, timezone, UTC

import pytest

import src.utc as utc
from src import utc as utc_module
from src.cache.sqlite_cache import ScraperCache

from tests.test_cache import make_trip


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_cache(tmp_path, ttl_hours=1) -> ScraperCache:
    return ScraperCache(ttl_hours=ttl_hours, db_path=tmp_path / "utc_cache.db")


class FakeClock:
    """Relógio determinístico: substitui ``utc.agora_utc`` (módulo do cache)."""

    def __init__(self, t0: float = 1_700_000_000.0) -> None:
        self.now = float(t0)

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock(monkeypatch) -> FakeClock:
    fake = FakeClock()
    # O cache chama ``utc.agora_utc()`` no módulo importado — trocar o
    # atributo no módulo ``src.utc`` afeta todas as referências.
    monkeypatch.setattr(utc_module, "agora_utc", fake)
    return fake


def _set_row(cache: ScraperCache, source="test", origin="A", dest="B", date_str="2026-09-12") -> None:
    cache.set(source, origin, dest, date_str, [make_trip()])


def _get_row(cache: ScraperCache, source="test", origin="A", dest="B", date_str="2026-09-12"):
    return cache.get(source, origin, dest, date_str)


def _write_legacy_row(conn, ts, source="test", date_str="2026-09-12") -> None:
    """Grava uma linha do formato LEGADO (epoch inteiro, como o cache
    sempre gravou via ``int(time.time())``) direto no SQLite."""
    conn.execute(
        """
        INSERT INTO cache (source, origin, destination, travel_date, data, timestamp)
        VALUES (?, 'A', 'B', ?, ?, ?)
        """,
        (source, date_str, "[]", ts),
    )
    conn.commit()


def _change_tz(tz_name: str) -> None:
    """Muda o TZ do processo (POSIX). No Windows é no-op — e isso não
    importa: a asserção é a MESMA nos dois mundos, pois a expiração é
    epoch-pura (``time.time()`` não conhece fuso)."""
    os.environ["TZ"] = tz_name
    if hasattr(time, "tzset"):  # POSIX; não existe no win32
        time.tzset()


def _restore_original_tz() -> None:
    os.environ.pop("TZ", None)
    if hasattr(time, "tzset"):
        time.tzset()


# ---------------------------------------------------------------------------
# src.utc — helpers
# ---------------------------------------------------------------------------

def test_utc_from_ts_devolve_aware_utc():
    dt = utc.utc_from_ts(0)
    assert dt == datetime(1970, 1, 1, tzinfo=UTC)
    assert dt.utcoffset() == timedelta(0)
    # int legado também é aceito
    assert utc.utc_from_ts(1767225600) == datetime(2026, 1, 1, tzinfo=UTC)


def test_ts_from_dt_assume_naive_como_utc():
    # naive → interpretado como UTC (regra documentada — a armadilha que
    # datetime.timestamp() puro cometia: interpretar naive como LOCAL).
    assert utc.ts_from_dt(datetime(2026, 1, 1, tzinfo=UTC)) == 1767225600.0
    assert utc.ts_from_dt(datetime(2026, 1, 1)) == 1767225600.0
    # aware em outro fuso converte corretamente (21h BRT == 00h UTC)
    brt = timezone(timedelta(hours=-3))
    assert utc.ts_from_dt(datetime(2025, 12, 31, 21, 0, tzinfo=brt)) == 1767225600.0


def test_agora_utc_e_float_close_do_time():
    t0 = time.time()
    t1 = utc.agora_utc()
    t2 = time.time()
    assert isinstance(t1, float)
    assert t0 <= t1 <= t2


def test_data_hoje_brt_e_date_de_calendario_local():
    d = utc.data_hoje_brt()
    assert isinstance(d, date)
    assert d == date.today()


def test_search_result_searched_at_default_e_aware_utc(monkeypatch):
    """MODEL-1: ``SearchResult.searched_at`` sai AWARE UTC pelo relógio
    central (utc_from_ts(agora_utc())), nunca naive local — o antigo
    ``datetime.now()`` quebra o contrato do módulo utc (naive ≠ UTC)."""
    import src.core.models as models_module
    from src.core.models import City, SearchResult

    fixed_epoch = 1_767_225_600.0  # 2026-01-01T00:00:00Z
    monkeypatch.setattr(models_module, "agora_utc", lambda: fixed_epoch)

    sp = City(name="São Paulo", state="SP", lat=-23.55, lon=-46.63)
    rj = City(name="Rio de Janeiro", state="RJ", lat=-22.9, lon=-43.2)
    sr = SearchResult(origin=sp, destination=rj, travel_date=date(2026, 12, 31))
    assert sr.searched_at == datetime(2026, 1, 1, tzinfo=UTC)
    assert sr.searched_at.tzinfo is not None and sr.searched_at.utcoffset() == timedelta(0)


# ---------------------------------------------------------------------------
# (a) fuso da máquina não altera o resultado
# ---------------------------------------------------------------------------

def test_mudar_tz_do_processe_nao_altera_expiracao(tmp_path, clock):
    """Seta em T0, muda o TZ do processo para vários fusos (BRT, UTC, NY,
    Tóquio), e a decisão de HIT/MISS continua idêntica — a expiração não
    conhece fuso nenhum: é comparação de epoch."""
    cache = _make_cache(tmp_path)  # ttl = 1h
    try:
        _set_row(cache)  # grava no epoch do relógio fake (1_700_000_000.0)
        for tz in ("America/Sao_Paulo", "UTC", "America/New_York", "Asia/Tokyo"):
            _change_tz(tz)
            assert _get_row(cache) is not None  # fresco em qualquer fuso

        clock.advance(3601)
        for tz in ("America/Sao_Paulo", "UTC", "America/New_York", "Asia/Tokyo"):
            _change_tz(tz)
            assert _get_row(cache) is None  # expirado em qualquer fuso
    finally:
        _restore_original_tz()
        cache.close()


def test_has_fresh_entries_tambem_independente_de_tz(tmp_path, clock):
    cache = _make_cache(tmp_path)
    try:
        _set_row(cache)
        for tz in ("UTC", "Asia/Tokyo"):
            _change_tz(tz)
            assert cache.has_fresh_entries("A", "B", "2026-09-12") is True
        clock.advance(3601)
        for tz in ("UTC", "Asia/Tokyo"):
            _change_tz(tz)
            assert cache.has_fresh_entries("A", "B", "2026-09-12") is False
    finally:
        _restore_original_tz()
        cache.close()


# ---------------------------------------------------------------------------
# (b) fronteira exata do TTL no epoch
# ---------------------------------------------------------------------------

def test_ttl_expira_exatamente_na_fronteira_do_epoch(tmp_path, clock):
    """``ts + ttl == now`` → ainda fresco (a regra é estrito ``<``);
    um instante depois → expirado."""
    cache = _make_cache(tmp_path)  # ttl = 3600 s
    try:
        t0 = clock.now
        _set_row(cache)
        clock.now = t0 + 3600  # exato na fronteira
        assert _get_row(cache) is not None
        clock.now = t0 + 3600 + 0.001  # além
        assert _get_row(cache) is None
    finally:
        cache.close()


def test_purge_expired_uses_epoch_cutoff(tmp_path, clock):
    cache = _make_cache(tmp_path)  # ttl = 3600 s
    try:
        _set_row(cache, source="s1")
        clock.advance(3599)
        cache.purge_expired()
        assert _get_row(cache, source="s1") is not None  # antes do corte: fica
        clock.advance(2)  # 3601 > 3600
        cache.purge_expired()
        assert _get_row(cache, source="s1") is None  # depois: varrido
    finally:
        cache.close()


# ---------------------------------------------------------------------------
# (c) legado: linhas antigas (epoch inteiro) e timestamps ilegíveis
# ---------------------------------------------------------------------------

def test_legado_linha_com_epoch_inteiro_fresca_le_como_HIT(tmp_path, clock):
    """Linha LEGADO (epoch int, fresca) continua lida como HIT — a
    comparação numérica int/float é exata (sem migração)."""
    cache = _make_cache(tmp_path)
    try:
        _write_legacy_row(cache.conn, int(clock.now))  # int de propósito
        assert _get_row(cache) == []  # HIT (lista vazia válida)
    finally:
        cache.close()


def test_legado_linha_com_epoch_inteiro_expirada_vira_MISS(tmp_path, clock):
    cache = _make_cache(tmp_path)  # ttl = 1h
    try:
        _write_legacy_row(cache.conn, int(clock.now) - 7200)  # 2h atrás, int
        assert _get_row(cache) is None
        remaining = cache.conn.execute(
            "SELECT COUNT(*) FROM cache WHERE source = 'test'"
        ).fetchone()[0]
        assert remaining == 0  # deletada lazily, como o caminho expirado normal
    finally:
        cache.close()


def test_legado_epoch_zero_1970_vira_MISS_sem_crash(tmp_path, clock):
    cache = _make_cache(tmp_path)
    try:
        _write_legacy_row(cache.conn, 0)  # epoch 1970 → há muito expirada
        assert _get_row(cache) is None
    finally:
        cache.close()


def test_timestamp_ilegivel_vira_MISS_e_remove_linha(tmp_path, clock):
    """Linha adulterada com texto na coluna de timestamp → não quebra a
    leitura: vira MISS, a linha é removida e ``has_fresh_entries`` a trata
    como fria (texto → affinity numérico → 0.0 → frio)."""
    cache = _make_cache(tmp_path)
    try:
        _set_row(cache)  # cria a linha com timestamp float válido
        cache.conn.execute(
            "UPDATE cache SET timestamp = 'nao-um-timestamp' WHERE source = 'test'",
        )
        cache.conn.commit()
        assert _get_row(cache) is None  # MISS, sem crash
        assert cache.has_fresh_entries("A", "B", "2026-09-12") is False
    finally:
        cache.close()


def test_set_grava_float_epoche_no_sqlite(tmp_path, clock):
    """Evidência UT-2: a coluna recebe epoch float (``time.time()``), e a
    CHAVE (source/origin/destination/date em isoformat) não muda."""
    cache = _make_cache(tmp_path)
    try:
        _set_row(cache)
        row = cache.conn.execute(
            "SELECT source, origin, destination, travel_date, timestamp FROM cache"
        ).fetchone()
        assert row[:4] == ("test", "A", "B", "2026-09-12")  # chave estável
        ts = row[4]
        assert isinstance(ts, (int, float))
        assert ts == pytest.approx(clock.now)
    finally:
        cache.close()

"""13: malhas cache — carga 1x e gravação 1x por refresh.

Os scripts ``backend/scripts/fetch_cities.py`` e ``fetch_cities_fast.py``
(herança de 2026-09) re-parseavam o ``data/malhas_cache.json`` (~175 MB)
e re-dumpavam-no POR MUNICÍPIO: 9,5 s de parse + 47,5 s de dump por
município novo (medição registrada). A correção mantém o cache em memória
(UMA carga lazy por processo) e grava UMA vez no fim do refresh (só se
houve fetch novo).

Hermetic: JSON fake pequeno em ``tmp_path``; o IBGE (municípios) e o
fetch de malha são servidos por um ``urlopen`` fake — zero rede. O
módulo é carregado FRESKO por teste (importlib, como no cli_cities) —
o estado de memória (``_MALHAS_MEM``/``_MALHAS_DIRTY``) nasce zerado.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = PROJECT_ROOT / "backend" / "scripts"

#: GeoJSON mínimo — centroid (0.4, 0.4) p/ qualquer malha fake (5 pontos, anel fechado).
FAKE_MALHA = {
    "type": "FeatureCollection",
    "features": [
        {"geometry": {"type": "Polygon",
                      "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}}
    ],
}

FAKE_MUNIS = [
    {"id": 1, "nome": "Alfa", "microrregiao": {"mesorregiao": {"UF": {"sigla": "RO"}}}},
    {"id": 2, "nome": "Beta", "microrregiao": {"mesorregiao": {"UF": {"sigla": "RO"}}}},
]

MUNICIPIOS_URL = "https://servicodados.ibge.gov.br/api/v1/localidades/municipios"
MALHAS_URL_PREFIX = "https://servicodados.ibge.gov.br/api/v3/malhas/municipios/"


def _load_script(module_name: str, file_name: str):
    """Carrega o script por importlib (caminho sem ``__init__.py``) —
    MESMO padrão do ``cli_cities._fetch_ibge_municipios``. Nome único por
    chamada → estado de módulo sempre limpo."""
    spec = importlib.util.spec_from_file_location(module_name, SCRIPTS / file_name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _seed_malhas_file(path: Path, entries: dict) -> None:
    path.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")


class _FakeResp:
    """Resposta de urlopen fake (read + protocol de contexto, como o real)."""

    def __init__(self, payload: bytes):
        self._payload = payload

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeUrlopen:
    """urlopen fake: serve a lista de municípios (fast, fetch inline) e as
    malhas dos ids em ``available`` — resto falha (como a API sem
    geometria). Registra TODA url servida (prova de "só o necessário")."""

    def __init__(self, available: set[int]):
        self.available = available
        self.served: list[str] = []

    def __call__(self, url, *args, **kwargs):
        # o fast entrega um urllib.request.Request (fetch inline de
        # municípios) — extrai a url de fato servida:
        served_url = getattr(url, "full_url", None) or url
        self.served.append(served_url)
        if served_url.startswith(MUNICIPIOS_URL):
            return _FakeResp(json.dumps(FAKE_MUNIS).encode("utf-8"))
        if served_url.startswith(MALHAS_URL_PREFIX):
            # a query (?formato=application/vnd.geo+json) tem '/' dentro —
            # tirar a query ANTES do split('/'):
            ibge_id = int(served_url.split("?", 1)[0].split("/")[-1])
            if ibge_id in self.available:
                return _FakeResp(json.dumps(FAKE_MALHA).encode("utf-8"))
        raise RuntimeError(f"urlopen fake sem resposta p/ {served_url} (hermetic)")


def _count_calls(counter: list, orig, kind: str):
    """Espera (kind, caminho) — para provar 1 carga / 1 gravação por
    refresh, filtrando pelo caminho do malhas_cache.json."""
    def counted(path, *args, **kwargs):
        counter.append((kind, str(path)))
        return orig(path, *args, **kwargs)
    return counted


# ---------------------------------------------------------------------------
# fetch_cities.py — fetch_ibge_malha + main()
# ---------------------------------------------------------------------------

def test_fetch_cities_malhas_loaded_once_saved_once(tmp_path, monkeypatch):
    """1 refresh: 1 carga do malhas_cache.json + 1 gravação (no fim).
    O id em cache não volta nem p/ rede nem p/ disco; o id novo sai da
    rede 1x e fica no cache gravado."""

    mod = _load_script("test_fc_malhas_a", "fetch_cities.py")
    malhas_path = tmp_path / "malhas_cache.json"
    _seed_malhas_file(malhas_path, {"1": FAKE_MALHA})  # "1" já em cache
    monkeypatch.setattr(mod, "DATA_PATH", tmp_path / "cidades_brazil.json")
    monkeypatch.setattr(mod, "MALHAS_CACHE", malhas_path)
    monkeypatch.setattr(mod, "fetch_ibge_municipios", lambda: FAKE_MUNIS)

    loads: list[tuple] = []
    saves: list[tuple] = []
    monkeypatch.setattr(mod, "load_cache", _count_calls(loads, mod.load_cache, "load"))
    monkeypatch.setattr(mod, "save_cache", _count_calls(saves, mod.save_cache, "save"))

    fake = _FakeUrlopen(available={2})  # malha do "2" disponível p/ fetch
    monkeypatch.setattr("urllib.request.urlopen", fake)

    rc = mod.main()
    assert rc is None  # main() não devolve código (script histórico)

    # 13: carga UMA vez (o lazy _malhas_cache no 1º fetch) — não 1x/município:
    malhas_loads = [p for kind, p in loads if p.endswith("malhas_cache.json")]
    assert malhas_loads == [str(malhas_path)], f"cargas: {loads}"
    # gravação UMA vez no fim (flush) — não POR município:
    malhas_saves = [p for kind, p in saves if p.endswith("malhas_cache.json")]
    assert len(malhas_saves) == 1, f"gravações: {saves}"

    # rede: só o "2" (o "1" veio do cache em memória):
    assert fake.served.count(MALHAS_URL_PREFIX + "2?formato=application/vnd.geo+json") == 1
    assert not any(u.startswith(MALHAS_URL_PREFIX + "1") for u in fake.served)

    # saída: 2 cidades com o centroid fake; o cache em disco ganhou o "2":
    cities = json.loads((tmp_path / "cidades_brazil.json").read_text(encoding="utf-8"))
    assert {(c["name"], c["lat"], c["lon"]) for c in cities} == {
        ("Alfa", 0.4, 0.4), ("Beta", 0.4, 0.4)}
    on_disk = json.loads(malhas_path.read_text(encoding="utf-8"))
    assert set(on_disk) == {"1", "2"}


def test_fetch_cities_malhas_all_cached_no_network_no_save(tmp_path, monkeypatch):
    """2º refresh (tudo em cache): ZERO rede de malhas e ZERO gravação
    (dirty=False → flush pula o dump de 47,5 s)."""

    mod = _load_script("test_fc_malhas_b", "fetch_cities.py")
    malhas_path = tmp_path / "malhas_cache.json"
    _seed_malhas_file(malhas_path, {"1": FAKE_MALHA, "2": FAKE_MALHA})
    monkeypatch.setattr(mod, "DATA_PATH", tmp_path / "cidades_brazil.json")
    monkeypatch.setattr(mod, "MALHAS_CACHE", malhas_path)
    monkeypatch.setattr(mod, "fetch_ibge_municipios", lambda: FAKE_MUNIS)

    saves: list[tuple] = []
    monkeypatch.setattr(mod, "save_cache", _count_calls(saves, mod.save_cache, "save"))

    fake = _FakeUrlopen(available={1, 2})
    monkeypatch.setattr("urllib.request.urlopen", fake)

    mod.main()

    assert not any(u.startswith(MALHAS_URL_PREFIX) for u in fake.served)
    assert not [p for kind, p in saves if p.endswith("malhas_cache.json")], "flush só grava se dirty"
    cities = json.loads((tmp_path / "cidades_brazil.json").read_text(encoding="utf-8"))
    assert len(cities) == 2


# ---------------------------------------------------------------------------
# fetch_cities_fast.py — fetch_malha + main() (fetch inline de municípios)
# ---------------------------------------------------------------------------

def test_fetch_cities_fast_malhas_loaded_once_saved_once(tmp_path, monkeypatch):
    """1 refresh do FAST: 1 carga + 1 gravação do cache de malhas; o
    fetch inline de municípios segue (fora do escopo 13 — 1x/refresh já)."""

    mod = _load_script("test_fc_fast_malhas_a", "fetch_cities_fast.py")
    malhas_path = tmp_path / "malhas_cache.json"
    _seed_malhas_file(malhas_path, {"1": FAKE_MALHA})
    monkeypatch.setattr(mod, "DATA_PATH", tmp_path / "cidades_brazil.json")
    monkeypatch.setattr(mod, "MALHAS_CACHE", malhas_path)

    loads: list[tuple] = []
    saves: list[tuple] = []
    monkeypatch.setattr(mod, "load_cache", _count_calls(loads, mod.load_cache, "load"))
    monkeypatch.setattr(mod, "save_cache", _count_calls(saves, mod.save_cache, "save"))

    fake = _FakeUrlopen(available={2})
    monkeypatch.setattr("urllib.request.urlopen", fake)

    mod.main()

    malhas_loads = [p for kind, p in loads if p.endswith("malhas_cache.json")]
    assert malhas_loads == [str(malhas_path)], f"cargas: {loads}"
    assert len([p for kind, p in saves if p.endswith("malhas_cache.json")]) == 1

    # rede de malhas: só o "2"; o "1" veio do cache:
    assert not any(u.startswith(MALHAS_URL_PREFIX + "1") for u in fake.served)
    assert fake.served.count(MALHAS_URL_PREFIX + "2?formato=application/vnd.geo+json") == 1

    cities = json.loads((tmp_path / "cidades_brazil.json").read_text(encoding="utf-8"))
    assert {(c["name"], c["lat"], c["lon"]) for c in cities} == {
        ("Alfa", 0.4, 0.4), ("Beta", 0.4, 0.4)}
    on_disk = json.loads(malhas_path.read_text(encoding="utf-8"))
    assert set(on_disk) == {"1", "2"}

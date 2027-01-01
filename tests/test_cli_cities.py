"""T27: `findbus cities --check` — diff do catálogo local vs IBGE.

Hermetic: o diff é puro (listas injetadas); o main recebe fetch_fn/run_refresh_fn
mockados — zero rede, zero subprocesso.
"""
import json
import sys

from src import cli_cities


def _muni(mid, nome, uf="RO", cadeia="microrregiao"):
    """Município na forma exata da API v1 do IBGE (com a cadeia de UF que o
    fetch_cities já saboreia: microrregião→mesorregião→UF, com fallback
    em regiao-imediata→regiao-intermediaria→UF)."""
    m = {"id": mid, "nome": nome}
    if cadeia == "regiao-imediata":
        m["regiao-imediata"] = {"regiao-intermediaria": {"UF": {"sigla": uf}}}
    else:
        m["microrregiao"] = {"mesorregiao": {"UF": {"sigla": uf}}}
    return m


LOCAL = [
    {"ibge_id": "1100015", "name": "Alta Floresta D'Oeste", "state": "RO",
     "lat": -12.5, "lon": -62.4},
    {"ibge_id": "1100023", "name": "Ariquemes", "state": "RO",
     "lat": -9.9, "lon": -62.9},
    {"ibge_id": "2100000", "name": "Abadia de Goias", "state": "GO",
     "lat": -16.1, "lon": -48.6},  # IBGE renomeou p/ "Abadia de Goiás" (acentuado)
    {"ibge_id": "3304557", "name": "Rio de Janeiro", "state": "SP",  # UF errada de propósito
     "lat": -22.9, "lon": -43.1},
    {"name": "Sem Id", "state": "XX", "lat": 0.0, "lon": 0.0},      # ibge_id ausente
    {"ibge_id": "9999999", "name": "Sem Coordenadas", "state": "DF",
     "lat": None, "lon": None},
]


def test_diff_reports_every_category():
    ibge = [
        _muni(1100015, "ALTA FLORESTA D'OESTE"),
        _muni(1100023, "ARIQUEMES"),
        _muni(2100000, "ABADIA DE GOIÁS", uf="GO"),  # acentuado no IBGE, mesma UF
        _muni(3304557, "RIO DE JANEIRO", uf="RJ"),
        _muni(2300100, "NOVO MUNICÍPIO", uf="CE"),  # novo no IBGE
    ]
    diff = cli_cities.diff_cities(LOCAL, ibge)
    assert diff["missing_in_local"] == [
        {"ibge_id": "2300100", "name": "NOVO MUNICÍPIO", "uf": "CE"}
    ]
    # o id 9999999 ("Sem Coordenadas") não existe no IBGE → excesso local
    assert diff["extra_in_local"] == [
        {"ibge_id": "9999999", "name": "Sem Coordenadas", "uf": "DF"}
    ]
    # "Abadia de Goias" vs "ABADIA DE GOIÁS": normalização NFD derruba o acento
    # → NÃO é renomeação (verdadeira renomeação teria raiz diferente)
    assert diff["renamed"] == []
    assert diff["uf_changed"] == [
        {"ibge_id": "3304557", "local": "SP", "ibge": "RJ"}
    ]
    assert diff["missing_ibge_id"] == ["Sem Id"]
    assert diff["missing_coords"] == ["Sem Coordenadas"]


def test_diff_renames_and_removed():
    local = [
        {"ibge_id": "1", "name": "Velha Nome", "state": "BA", "lat": 1.0, "lon": 1.0},
        {"ibge_id": "2", "name": "Extinta Cidade", "state": "BA", "lat": 1.0, "lon": 1.0},
    ]
    ibge = [
        _muni(1, "NOVO NOME", uf="BA"),
        # id 2 sumiu do IBGE
    ]
    diff = cli_cities.diff_cities(local, ibge)
    assert diff["renamed"] == [
        {"ibge_id": "1", "local": "Velha Nome", "ibge": "NOVO NOME"}
    ]
    assert diff["extra_in_local"] == [
        {"ibge_id": "2", "name": "Extinta Cidade", "uf": "BA"}
    ]


def test_diff_uf_chain_fallback_regioes():
    """Sem microrregião (IBGE muda a cadeia às vezes): usa regiao-imediata."""
    m = _muni(1100015, "ALTA FLORESTA D'OESTE", cadeia="regiao-imediata")
    assert cli_cities._ibge_uf(m) == "RO"


# ---------------------------------------------------------------- main (hermetic)


def _write_local(tmp_path, rows):
    path = tmp_path / "cidades.json"
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return path


def test_main_check_with_mocked_fetch(tmp_path, capsys):
    local_file = _write_local(tmp_path, LOCAL)
    ibge = [_muni(1100015, "ALTA FLORESTA D'OESTE"), _muni(1100023, "ARIQUEMES")]
    rc = cli_cities.main(["--check"], data_path=local_file,
                         fetch_fn=lambda: ibge)
    assert rc == 0
    out = capsys.readouterr().out
    assert "6 locais × 2 IBGE" in out
    assert "novos no IBGE (faltando no local): 0" in out
    assert "sumiram do IBGE (excesso local)" in out


def test_main_check_json_dump(tmp_path, capsys):
    local_file = _write_local(tmp_path, LOCAL)
    rc = cli_cities.main(["--check", "--json"], data_path=local_file,
                         fetch_fn=lambda: [_muni(1100015, "ALTA FLORESTA D'OESTE")])
    assert rc == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["missing_coords"] == ["Sem Coordenadas"]
    assert "Sem Id" in parsed["missing_ibge_id"]


def test_main_check_ibge_unavailable_returns_1(tmp_path, capsys):
    local_file = _write_local(tmp_path, LOCAL)

    def boom():
        raise RuntimeError("IBGE fora do ar")

    rc = cli_cities.main(["--check"], data_path=local_file, fetch_fn=boom)
    assert rc == 1
    assert "IBGE indisponível" in capsys.readouterr().out


def test_main_refresh_delegates_to_existing_script(tmp_path):
    calls = []

    def fake_runner(python_exe, script):
        calls.append((python_exe, str(script)))
        return 0

    rc = cli_cities.main(["--refresh"], run_refresh_fn=fake_runner)
    assert rc == 0
    assert len(calls) == 1
    # delega ao script existente de fetch (fetch_cities.py), não duplica;
    # o primeiro argumento é o python do interpretador corrente
    assert calls[0][1] == str(cli_cities.REFRESH_SCRIPT)
    assert calls[0][0] == sys.executable


def test_main_refresh_propagates_script_failure():
    rc = cli_cities.main(["--refresh"], run_refresh_fn=lambda *a: 3)
    assert rc == 3


def test_check_never_writes_to_local(tmp_path, capsys):
    """--check é somente leitura: o arquivo local é inalterado."""
    local_file = _write_local(tmp_path, LOCAL)
    snapshot = local_file.read_text(encoding="utf-8")
    cli_cities.main(["--check"], data_path=local_file,
                    fetch_fn=lambda: [_muni(1100015, "ALTA FLORESTA D'OESTE")])
    assert local_file.read_text(encoding="utf-8") == snapshot

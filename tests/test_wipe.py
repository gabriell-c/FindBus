"""Testes do subcomando `findbus wipe` (LGPD: canal de eliminação do titular).

Cobre: o que o wipe remove (stealth_state/, browser_profile/, *.db, *.html,
*.log e malhas_cache.json), o que ele NÃO toca (cidades_brazil.json e demais
arquivos versionados), o no-op em data/ vazio, o fluxo de confirmação
interativa da CLI, o cancelamento seguro sem TTY (EOFError) e a env
FINDBUS_LOG_LEVEL.
"""

import logging
import sys
from pathlib import Path

import pytest

from src import main as main_mod
from src.main import cli_entrypoint, wipe_data, wipe_targets


def _seed_data_dir(data_dir: Path) -> None:
    """Monta um data/ realista: estado stealth, perfis, caches, dumps/logs
    de debug e dados versionados."""
    (data_dir / "stealth_state" / "identities").mkdir(parents=True)
    (data_dir / "stealth_state" / "pool.json").write_text("{}", encoding="utf-8")
    (data_dir / "stealth_state" / "rotation_events.jsonl").write_text("", encoding="utf-8")
    (data_dir / "browser_profile" / "clickbus").mkdir(parents=True)
    (data_dir / "scraper_cache.db").write_bytes(b"sqlite-header")
    # CORE-P4: alvos estendidos do wipe (dumps de debug, logs, malha em cache)
    (data_dir / "queropassagem_debug.html").write_text("<html/>", encoding="utf-8")
    (data_dir / "e2e_next.log").write_text("log", encoding="utf-8")
    (data_dir / "malhas_cache.json").write_text("{}", encoding="utf-8")
    (data_dir / "cidades_brazil.json").write_text("[]", encoding="utf-8")
    (data_dir / "hubs_coordenadas.json").write_text("{}", encoding="utf-8")


@pytest.fixture()
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Aponta o wipe da CLI para um tmp_path sem tocar os dados reais do repo."""
    seeded = tmp_path / "data"
    _seed_data_dir(seeded)
    monkeypatch.setattr(main_mod, "_default_data_dir", lambda: seeded)
    return seeded


def test_wipe_removes_state_and_cache_keeps_versioned(tmp_path: Path) -> None:
    data = tmp_path / "data"
    _seed_data_dir(data)
    removed = wipe_data(data)

    assert not (data / "stealth_state").exists()
    assert not (data / "browser_profile").exists()
    assert not (data / "scraper_cache.db").exists()
    # CORE-P4: alvos estendidos (dumps, logs, malha em cache) também saem
    assert not (data / "queropassagem_debug.html").exists()
    assert not (data / "e2e_next.log").exists()
    assert not (data / "malhas_cache.json").exists()
    # nada fora da lista de alvos é tocado:
    assert (data / "cidades_brazil.json").is_file()
    assert (data / "hubs_coordenadas.json").is_file()
    assert set(p.name for p in removed) == {
        "stealth_state", "browser_profile", "malhas_cache.json",
        "scraper_cache.db", "queropassagem_debug.html", "e2e_next.log",
    }


def test_wipe_is_noop_on_empty_or_missing_data_dir(tmp_path: Path) -> None:
    assert wipe_data(tmp_path / "data") == []
    assert wipe_data(tmp_path / "nao-existe") == []


def test_wipe_targets_lists_only_existing_paths(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "scraper_cache.db").write_bytes(b"")
    names = [t.name for t in wipe_targets(data)]
    assert names == ["scraper_cache.db"]  # pastas ainda inexistentes ficam fora


def test_wipe_targets_covers_wal_sidecars(tmp_path: Path) -> None:
    """14: em journal_mode=WAL um crash pode deixar -wal/-shm por trás —
    o canal LGPD tem que cobrir os sidecars (o glob ``*.db`` sozinho não
    pega; em close normal eles já somem — este é o caso de crash)."""
    data = tmp_path / "data"
    data.mkdir()
    (data / "scraper_cache.db").write_bytes(b"")
    (data / "scraper_cache.db-wal").write_bytes(b"")
    (data / "scraper_cache.db-shm").write_bytes(b"")
    names = [t.name for t in wipe_targets(data)]
    assert set(names) == {"scraper_cache.db", "scraper_cache.db-wal", "scraper_cache.db-shm"}


def test_cli_wipe_with_yes_flag_removes(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["findbus", "wipe", "--yes"])
    cli_entrypoint()

    assert not data_dir.joinpath("stealth_state").exists()
    assert not data_dir.joinpath("browser_profile").exists()
    assert not data_dir.joinpath("scraper_cache.db").exists()
    assert data_dir.joinpath("cidades_brazil.json").is_file()


def test_cli_wipe_cancel_keeps_everything(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["findbus", "wipe"])
    monkeypatch.setattr("builtins.input", lambda _prompt: "n")
    cli_entrypoint()

    assert data_dir.joinpath("stealth_state").is_dir()
    assert data_dir.joinpath("scraper_cache.db").is_file()


def test_cli_wipe_confirm_removes(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["findbus", "wipe"])
    monkeypatch.setattr("builtins.input", lambda _prompt: "s")
    cli_entrypoint()

    assert not data_dir.joinpath("stealth_state").exists()


def test_cli_wipe_skips_prompt_when_nothing_to_do(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(main_mod, "_default_data_dir", lambda: tmp_path / "data-vazio")
    monkeypatch.setattr(sys, "argv", ["findbus", "wipe"])

    def _no_prompt(_prompt: str) -> str:
        pytest.fail("sem alvos não deve haver prompt de confirmação")

    monkeypatch.setattr("builtins.input", _no_prompt)
    cli_entrypoint()
    assert "nada para apagar" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# CORE-P4: wipe sem TTY (EOFError) cancela em vez de dar traceback
# ---------------------------------------------------------------------------

def test_cli_wipe_eoferror_cancels_without_traceback(data_dir: Path, monkeypatch: pytest.MonkeyPatch,
                                                      capsys: pytest.CaptureFixture[str]) -> None:
    """stdin fechado (CI/pipe vazio): input() levanta EOFError → tratar como
    CANCELAMENTO (o traceback antigo aparecia no lugar de 'Wipe cancelado')."""
    monkeypatch.setattr(sys, "argv", ["findbus", "wipe"])

    def _closed_stdin(_prompt: str) -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", _closed_stdin)
    cli_entrypoint()  # não pode lançar

    out = capsys.readouterr().out
    assert "Wipe cancelado" in out
    # nada foi apagado
    assert data_dir.joinpath("stealth_state").is_dir()
    assert data_dir.joinpath("scraper_cache.db").is_file()


def test_cli_wipe_removes_extended_targets(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """CORE-P4: o wipe CLI cobre data/*.html, data/*.log e malhas_cache.json
    (não só o estado stealth/perfis/*.db)."""
    monkeypatch.setattr(sys, "argv", ["findbus", "wipe", "--yes"])
    cli_entrypoint()

    assert not data_dir.joinpath("queropassagem_debug.html").exists()
    assert not data_dir.joinpath("e2e_next.log").exists()
    assert not data_dir.joinpath("malhas_cache.json").exists()
    assert data_dir.joinpath("cidades_brazil.json").is_file()


# ---------------------------------------------------------------------------
# FINDBUS_LOG_LEVEL: env respeitada no basicConfig do wipe
# ---------------------------------------------------------------------------

def test_wipe_log_level_env_overrides(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """FINDBUS_LOG_LEVEL=DEBUG sobe o nível do log do wipe; default é INFO."""
    root = logging.getLogger()
    saved_level = root.level
    monkeypatch.setattr(sys, "argv", ["findbus", "wipe", "--yes"])
    monkeypatch.setenv("FINDBUS_LOG_LEVEL", "DEBUG")
    try:
        cli_entrypoint()
        assert root.level == logging.DEBUG
    finally:
        monkeypatch.delenv("FINDBUS_LOG_LEVEL", raising=False)
        root.setLevel(saved_level)


def test_wipe_log_level_invalid_falls_back_to_info(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = logging.getLogger()
    saved_level = root.level
    monkeypatch.setattr(sys, "argv", ["findbus", "wipe", "--yes"])
    monkeypatch.setenv("FINDBUS_LOG_LEVEL", "NIVEL-MAO")
    try:
        cli_entrypoint()
        assert root.level == logging.INFO
    finally:
        monkeypatch.delenv("FINDBUS_LOG_LEVEL", raising=False)
        root.setLevel(saved_level)

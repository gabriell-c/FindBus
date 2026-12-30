"""Testes do subcomando `findbus wipe` (LGPD: canal de eliminação do titular).

Cobre: o que o wipe remove (stealth_state/, browser_profile/, *.db), o que
ele NÃO toca (cidades_brazil.json e demais arquivos versionados), o no-op em
data/ vazio e o fluxo de confirmação interativa da CLI.
"""

import sys
from pathlib import Path

import pytest

from src import main as main_mod
from src.main import cli_entrypoint, wipe_data, wipe_targets


def _seed_data_dir(data_dir: Path) -> None:
    """Monta um data/ realista: estado stealth, perfis, cache e dados versionados."""
    (data_dir / "stealth_state" / "identities").mkdir(parents=True)
    (data_dir / "stealth_state" / "pool.json").write_text("{}", encoding="utf-8")
    (data_dir / "stealth_state" / "rotation_events.jsonl").write_text("", encoding="utf-8")
    (data_dir / "browser_profile" / "clickbus").mkdir(parents=True)
    (data_dir / "scraper_cache.db").write_bytes(b"sqlite-header")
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
    # nada fora da lista de alvos é tocado:
    assert (data / "cidades_brazil.json").is_file()
    assert (data / "hubs_coordenadas.json").is_file()
    assert len(removed) == 3
    assert set(p.name for p in removed) == {"stealth_state", "browser_profile", "scraper_cache.db"}


def test_wipe_is_noop_on_empty_or_missing_data_dir(tmp_path: Path) -> None:
    assert wipe_data(tmp_path / "data") == []
    assert wipe_data(tmp_path / "nao-existe") == []


def test_wipe_targets_lists_only_existing_paths(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "scraper_cache.db").write_bytes(b"")
    names = [t.name for t in wipe_targets(data)]
    assert names == ["scraper_cache.db"]  # pastas ainda inexistentes ficam fora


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

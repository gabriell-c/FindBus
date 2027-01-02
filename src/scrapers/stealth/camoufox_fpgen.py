"""Caminho browser do Camoufox em caminhos não-ASCII — diagnóstico e fix do modelo fpgen.

Causa raiz (diagnosticado no dev 2027-01): o fallback ``_scrape_camoufox``
quebrava ANTES de qualquer rede. ``Camoufox(...)`` gera o fingerprint via
fpgen, e o fpgen abre ``fpgen/data/values.dat.zst`` pela extensão nativa
``indexed_zstd``. Essa extensão converte o caminho str para bytes UTF-8 e, no
Windows, o C runtime interpreta bytes de caminho como ANSI (CP_ACP=1252):
com um caractere não-ASCII no caminho do venv (ex.: ``Área de Trabalho``)
o ``fopen`` falha e sai ``ValueError: Unable to create a ZSTDSeekContext``.

Fix (classe A — SEM dependência nova, reusa o que já está instalado):
descompressão SELETIVA de ``values.dat``. O ``get_dat_file()`` do fpgen
prefere ``values.dat`` (``open()``, Python puro / API wide, imune a
não-ASCII) ao ``.zst`` (``indexed_zstd``). O descompresso é validado contra
o pin do camoufox (``fpgen-model.json`` → ``decompressed_sha256``) e os
três ``.zst`` ficam INTACTOS: o guard do camoufox (``ensure_fpgen_model`` /
``is_pinned``) só aceita um ``values.dat`` descompresso com o hash do pin, e
o ``python -m fpgen decompress`` está fora de cogitação (descomprime os 3 e
APAGA os .zst → o ``is_pinned`` falha e o guard re-baixa o modelo).

Operacional: após ``uv sync``/recriação do venv o modelo volta só como
``.zst`` — é rodar este módulo de novo; a seção "Caminho browser" do
``findbus doctor`` detecta a regressão. Alternativa estrutural (opcional):
mover o projeto para um caminho ASCII.

Uso:
    python -m src.scrapers.stealth.camoufox_fpgen
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import sys
from pathlib import Path

VALUES_DAT = "values.dat"
VALUES_DAT_ZST = "values.dat.zst"
PIN_FILE = "fpgen-model.json"
PIN_STAMP = ".pinned-model"
MODEL_ZST_FILES = ("fingerprint-network.json.zst", "values.dat.zst", "values.json.zst")

_HINT_REPAIR = (
    "rode: python -m src.scrapers.stealth.camoufox_fpgen "
    "(descomprime SOMENTE values.dat; os .zst ficam intactos) — "
    "reaplicar após `uv sync`/recriação do venv; alternativa: mover o projeto p/ caminho ASCII"
)


def _find_spec_dir(package: str) -> Path | None:
    """Pacote → diretório do package no site-packages (sem importá-lo).

    ``find_spec`` não executa o módulo — importante: importar o fpgen
    dispara o fetch do modelo (``assert_downloaded``) no 1º import.
    """
    spec = importlib.util.find_spec(package)
    if spec is None or spec.origin is None:
        return None
    return Path(spec.origin).parent


def _fpgen_data_dir() -> Path | None:
    base = _find_spec_dir("fpgen")
    return base / "data" if base else None


def _camoufox_pin_path() -> Path | None:
    base = _find_spec_dir("camoufox")
    if base is None:
        return None
    pin = base / PIN_FILE
    return pin if pin.exists() else None


def _camoufox_version() -> tuple[bool, str | None]:
    try:
        return True, importlib.metadata.version("camoufox")
    except importlib.metadata.PackageNotFoundError:
        return False, None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load_pin(pin_path: Path | None) -> dict | None:
    """Pin do camoufox (``fpgen-model.json``) — a fonte da verdade dos hashes."""
    if pin_path is None or not Path(pin_path).exists():
        return None
    try:
        return json.loads(Path(pin_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _default_binary_cache_dir() -> Path | None:
    """Cache do camoufox (mesmo caminho do ``pkgman`` dele, via platformdirs)."""
    try:
        from platformdirs import user_cache_dir
    except ImportError:
        return None
    return Path(user_cache_dir("camoufox"))


def _browser_binary_info(cache_dir: Path | None) -> dict:
    """O binário do browser está instalado? (só lê arquivos — sem rede/browser)."""
    cache = cache_dir if cache_dir is not None else _default_binary_cache_dir()
    info = {"installed": False, "active_version": None, "path": None}
    if cache is None or not cache.exists():
        return info
    active_rel: str | None = None
    cfg = cache / "config.json"
    if cfg.exists():
        try:
            active_rel = json.loads(cfg.read_text(encoding="utf-8")).get("active_version")
        except (OSError, json.JSONDecodeError):
            active_rel = None
    for candidate in ((cache / active_rel) if active_rel else None, cache):
        if candidate is None or not (candidate / "version.json").exists():
            continue
        return {
            "installed": True,
            "active_version": active_rel or "root",
            "path": str(candidate),
        }
    return info


def _probe_indexed_zstd(zst_path: Path) -> dict:
    """Tenta a mesma chamada que o fpgen faz no .zst (hermetic: só abre arquivo).

    É o ponto de ruptura exato no caminho não-ASCII; com ``values.dat`` em
    lugar nenhum disso importa — fica como evidência do quirk subacente.
    """
    try:
        import indexed_zstd
    except ImportError:
        return {"attempted": False, "ok": None, "error": "indexed_zstd ausente"}
    try:
        handle = indexed_zstd.IndexedZstdFile(str(zst_path))
        if hasattr(handle, "close"):
            handle.close()
        return {"attempted": True, "ok": True, "error": None}
    except Exception as exc:  # noqa: BLE001 - o erro aqui É o diagnóstico
        return {"attempted": True, "ok": False, "error": f"{type(exc).__name__}: {exc}"}


def inspect_fpgen_model(data_dir: Path | None, pin: dict | None) -> dict:
    """Estado real do modelo fpgen — sem abrir browser, sem rede, sem import do fpgen.

    Status possíveis: ``ok`` / ``needs_repair`` (values.dat ausente, .zst em
    ordem) / ``hash_mismatch`` / ``model_incomplete`` (arquivos do modelo
    faltando). O hash do values.dat é conferido contra o pin do camoufox
    (``pin['decompressed_sha256']['values.dat']``); sem pin, o arquivo presente
    fica ``unverified`` (aceito — é o estado que o fpgen lê em Python puro).
    """
    result: dict = {
        "installed": False,
        "data_dir": None,
        "pinned": None,
        "files": {name: False for name in (*MODEL_ZST_FILES, VALUES_DAT, PIN_STAMP)},
        "values_dat": {"exists": False, "sha256": None, "expected": None, "state": "missing"},
        "status": "model_incomplete",
        "hint": None,
    }
    if data_dir is None:
        result["hint"] = "fpgen ausente (rode `uv sync`)"
        return result
    if not Path(data_dir).exists():
        result["hint"] = ("modelo fpgen ausente: o 1º launch do Camoufox baixa o modelo "
                          "pinado (ou rode `python -m fpgen fetch` / `uv sync`)")
        return result
    data_dir = Path(data_dir)
    result["data_dir"] = str(data_dir)
    result["installed"] = True
    for name in (*MODEL_ZST_FILES, VALUES_DAT, PIN_STAMP):
        result["files"][name] = (data_dir / name).exists()

    expected = (pin or {}).get("decompressed_sha256", {}).get(VALUES_DAT)
    dat = data_dir / VALUES_DAT
    actual = _sha256_file(dat) if dat.exists() else None
    if dat.exists():
        state = "unverified" if expected is None else ("ok" if actual == expected else "hash_mismatch")
    else:
        state = "missing"
    result["values_dat"] = {"exists": dat.exists(), "sha256": actual, "expected": expected, "state": state}

    # stamp do modelo pinado (guarda o sha256 do archive; confere com o pin)
    stamp = data_dir / PIN_STAMP
    if stamp.exists():
        pin_sha = (pin or {}).get("sha256")
        result["pinned"] = pin_sha is None or stamp.read_text(encoding="utf-8").strip() == pin_sha

    if state in ("ok", "unverified"):
        result["status"] = "ok"
    elif state == "hash_mismatch":
        result["status"] = "hash_mismatch"
        result["hint"] = _HINT_REPAIR
    elif all(result["files"][n] for n in MODEL_ZST_FILES):
        result["status"] = "needs_repair"
        result["hint"] = _HINT_REPAIR
    else:
        result["status"] = "model_incomplete"
        result["hint"] = ("modelo fpgen ausente: o 1º launch do Camoufox baixa o modelo "
                          "pinado (ou rode `python -m fpgen fetch` / `uv sync`)")
    return result


def collect_browser_fallback(
    data_dir: Path | None = None,
    pin_path: Path | None = None,
    binary_cache_dir: Path | None = None,
    probe_indexed_zstd: bool = True,
) -> dict:
    """Seção "Caminho browser" do ``findbus doctor`` — 100% hermetic.

    Lê só estado no disco (dist-info, arquivos do modelo, cache do browser):
    não abre browser, não toca rede, não importa o fpgen. Os parâmetros
    permitem injetar caminhos sintéticos nos testes (default = resolver os
    reais desta máquina).
    """
    if data_dir is None:
        data_dir = _fpgen_data_dir()
    if pin_path is None:
        pin_path = _camoufox_pin_path()
    if binary_cache_dir is None:
        binary_cache_dir = _default_binary_cache_dir()

    cf_installed, cf_version = _camoufox_version()
    pin = load_pin(pin_path)
    fpgen = inspect_fpgen_model(data_dir, pin)

    zst = Path(data_dir) / VALUES_DAT_ZST if data_dir is not None else None
    probe = (_probe_indexed_zstd(zst)
             if (probe_indexed_zstd and zst is not None and zst.exists())
             else {"attempted": False, "ok": None, "error": None})

    status = fpgen["status"]
    cause: str | None = None
    hint = fpgen["hint"]
    if status == "needs_repair" and probe.get("ok") is True:
        # indexed_zstd ABRE o .zst neste caminho (caminho ASCII ou fora do
        # Windows): "values.dat ausente + .zst presentes" é o estado PINADO
        # normal — nada a consertar (reclassifica o false-positive p/ o
        # doctor não sugerir repair à toa em máquinas sem o quirk).
        fpgen["status"] = "ok"
        fpgen["hint"] = "nada a reparar: o fpgen lê o .zst direto neste caminho (o repair só é preciso em caminho não-ASCII no Windows)"
        fpgen["note"] = "values.dat ausente é o estado normal aqui (probe do indexed_zstd passou); o quirk ZSTDSeekContext só quebra em caminhos não-ASCII no Windows"
        status = "ok"
        hint = fpgen["hint"]
    if status == "needs_repair":
        if probe.get("attempted") and not probe.get("ok"):
            cause = (f"indexed_zstd não abre o .zst neste caminho ({probe.get('error')}) — com "
                    "values.dat ausente, o fallback Camoufox quebra antes de qualquer rede")
        elif data_dir and any(not ch.isascii() for ch in str(Path(data_dir))):
            cause = ("caminho do venv não-ASCII no Windows: a extensão indexed_zstd passa bytes "
                    "UTF-8 para o C runtime (interpretado como ANSI) e o fopen do .zst falha")
    if not cf_installed:
        status = "camoufox_missing"
        hint = "instale a dependência camoufox (`uv sync`) e rode `camoufox fetch`"

    return {
        "camoufox": {"installed": cf_installed, "version": cf_version},
        "browser_binary": _browser_binary_info(binary_cache_dir),
        "fpgen": fpgen,
        "indexed_zstd_probe": probe,
        "status": status,
        "cause": cause,
        "hint": hint,
    }


def repair_values_dat(
    data_dir: Path | None = None,
    pin_path: Path | None = None,
) -> dict:
    """O script de 1 função: descomprime SOMENTE ``values.dat.zst`` → ``values.dat``.

    O hash fixo do assert é o valor do pin do camoufox
    (``fpgen-model.json`` → ``decompressed_sha256["values.dat"]``) — lido do
    próprio pin, então segue certo quando o modelo for atualizado. Os ``.zst``
    nunca são tocados (ver docstring do módulo). Idempotente: com
    ``values.dat`` já correto, não reescreve nada.
    """
    if data_dir is None:
        data_dir = _fpgen_data_dir()
    if pin_path is None:
        pin_path = _camoufox_pin_path()
    if data_dir is None:
        return {"status": "error", "error": "fpgen não instalado (uv sync?)", "data_dir": None}

    data_dir = Path(data_dir)
    pin = load_pin(pin_path)
    expected = (pin or {}).get("decompressed_sha256", {}).get(VALUES_DAT)
    zst = data_dir / VALUES_DAT_ZST
    dat = data_dir / VALUES_DAT

    base: dict = {
        "data_dir": str(data_dir),
        "values_dat": str(dat),
        "zst": str(zst) if zst.exists() else None,
        "expected_sha256": expected,
        "zst_kept_intact": True,  # este fix NUNCA toca os .zst (guard do camoufox)
    }
    if not zst.exists() and not dat.exists():
        return {**base, "status": "model_incomplete",
                "error": "values.dat.zst ausente — rode `uv sync` ou `python -m fpgen fetch`"}
    if expected is None:
        if dat.exists():
            return {**base, "status": "unverified",
                    "error": "values.dat presente mas o camoufox instalado não declara o hash "
                             "do pin (fpgen-model.json sem decompressed_sha256) — aceite como está "
                             "ou atualize o camoufox"}
        return {**base, "status": "pin_incomplete",
                "error": "camoufox sem pin do modelo — atualize o camoufox (`uv sync`)"}

    if dat.exists() and _sha256_file(dat) == expected:
        return {**base, "status": "ok", "sha256": expected, "size_bytes": dat.stat().st_size}

    if not zst.exists():
        return {**base, "status": "error",
                "error": "values.dat corrompido (hash != pin) e values.dat.zst ausente — "
                          "rode `python -m fpgen fetch` para reinstalar o modelo"}

    import zstandard  # já é dependência declarada do fpgen (zero dep nova)

    # escrita atômica (mesmo padrão do write_atomic do camoufox)
    tmp = dat.with_name(f".{dat.name}.{os.getpid()}.tmp")
    try:
        dctx = zstandard.ZstdDecompressor()
        with open(zst, "rb") as src, open(tmp, "wb") as dst:
            dctx.copy_stream(src, dst)
        actual = _sha256_file(tmp)
        if actual != expected:
            raise ValueError(
                f"sha256 do values.dat descompresso ({actual}) != pin do camoufox ({expected}) — "
                "modelo fpgen não confere com o pin; rode `uv sync` e repita")
        os.replace(tmp, dat)
        return {**base, "status": "repaired", "sha256": actual, "size_bytes": dat.stat().st_size}
    finally:
        tmp.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Fix do caminho browser do Camoufox (modelo fpgen em caminho não-ASCII)")
    ap.parse_args(argv)

    result = repair_values_dat()
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    if result["status"] not in ("ok", "repaired"):
        print(f"\n[!!] {result.get('error') or 'não foi possível reparar o modelo fpgen'}", file=sys.stderr)
        return 1
    section = collect_browser_fallback()
    print("\n" + "=" * 60)
    print("Seção 'Caminho browser' do findbus doctor (estado após o fix):")
    print(json.dumps(section, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())

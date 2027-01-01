"""P01: CLI sem subcomando — modo interativo removido (Fase 3).

``cli_entrypoint()`` sem args deve imprimir mensagem clara e terminar com
código 1. A importação de src.main fica no corpo do teste para que o wrap de
stdout do módulo rode fora do pytest; a mensagem é capturada num StringIO
próprio (o capsys não enxerga o stdout substituído pelo módulo).
"""
import io
import sys

import pytest


def test_cli_entrypoint_no_args_exits_1_with_message(monkeypatch):
    from src.main import cli_entrypoint

    captured = io.StringIO()
    monkeypatch.setattr(sys, "argv", ["findbus"])
    monkeypatch.setattr(sys, "stdout", captured)
    with pytest.raises(SystemExit) as exc_info:
        cli_entrypoint()

    assert exc_info.value.code == 1
    out = captured.getvalue()
    assert "interativo removido" in out.lower()
    assert "backend/main.py" in out
    assert "findbus doctor" in out
    assert "findbus prewarm" in out
    # os subcomandos operacionais (T5/T6/T26/T27) aparecem na mesma mensagem
    for cmd in ("findbus status", "findbus report", "findbus cities"):
        assert cmd in out


def test_cli_dispatch_status_report_cities(monkeypatch):
    """T5/T26/T27: a dispatch do cli_entrypoint chama os módulos próprios e
    sys.exit o rc — os mains reais NUNCA rodam (mockados)."""
    import src.cli_cities
    import src.cli_report
    import src.cli_status
    from src.main import cli_entrypoint

    calls: list[str] = []

    def fake_main(tag):
        def _main(argv, *a, **kw):
            calls.append(tag)
            return 0
        return _main

    monkeypatch.setattr(src.cli_status, "main", fake_main("status"))
    monkeypatch.setattr(src.cli_report, "main", fake_main("report"))
    monkeypatch.setattr(src.cli_cities, "main", fake_main("cities"))

    for sub, rest in (("status", []), ("report", ["--md"]), ("cities", ["--check"])):
        monkeypatch.setattr(sys, "argv", ["findbus", sub, *rest])
        with pytest.raises(SystemExit) as exc_info:
            cli_entrypoint()
        assert exc_info.value.code == 0

    assert calls == ["status", "report", "cities"]

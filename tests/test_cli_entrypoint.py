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

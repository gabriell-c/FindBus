"""Fixtures de sessão da suíte — hermeticidade de estado (T31/T1).

O singleton de auditoria (``src.scrapers.stealth.audit.audit``) aponta para
o arquivo real ``data/stealth_state/rotation_events.jsonl``. Testes que
exercem o caminho BFF-dos-scrapers (ex.: "BFF respondeu mas o parse deu
zero" -> evento ``bff_drift`` gravado por ``record_bff_drift``) não
deviam escorrer pro estado real — além de poluir a auditoria, um
``bff_drift`` de teste recente FAZ o block detector absolver
``zero_results`` de verdade por 15min (atribuição T1). Nesta sessão
inteira, o singleton aponta para um arquivo em tmp (o resto da suíte usa
``RotationAudit(path=...)`` próprio ou patcheia ``orchestrator.audit``
direto, como no fixture ``orch``).
"""
import pytest


@pytest.fixture(scope="session", autouse=True)
def _hermetic_audit_singleton(tmp_path_factory):
    import src.scrapers.stealth.audit as audit_mod
    from src.scrapers.stealth.audit import RotationAudit

    original = audit_mod.audit
    audit_mod.audit = RotationAudit(
        path=tmp_path_factory.mktemp("audit_session") / "rotation_events.jsonl"
    )
    yield audit_mod.audit
    audit_mod.audit = original

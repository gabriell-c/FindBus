"""Relógio central do FindBus — decisões de fuso horário (UT-1/UT-2).

DECISÃO (escopo controlado, API pública estável):
- **Expiracy / estocagem interna** (TTL do cache, seed do e2e, timestamps de
  estado) usa **UTC-epoch em segundos (float unix, `time.time()`)** — é
  independente de fuso e reproduzível entre máquinas/CI. Nunca gravar datetime
  naive local em coluna de expiração.
- **Datas de usuário** são **DATA (sem hora) no calendário local** (BRT no
  nosso caso): a busca de "hoje" segue o dia do viajante, não o dia UTC. Elas
  entram como tal no pipeline (chave do cache é a data em isoformat — formato
  estável, não migra) e SAEM daqui por :func:`data_hoje_brt`.
- **Janela de horas mudas do pacer permanece BRT** — é regra de negócio
  ("humanos não buscam passagem entre 1h e 6h da manhã de Brasília"), não
  dado de expiração: documentada, **não migrada para UTC**.

Por que não migramos tudo: trocar as datas de calendário para UTC mudaria o
comportamento da busca (o "hoje" de um usuário em Brasília não é o "hoje" UTC
às 00h-03h59 BRT) — e quebraria a chave do cache, que outro trabalho em
paralelo (P4/backend) consome. O fix pragmático é estocagem em UTC-epoch +
datas de usuário como ``date`` local.
"""

import time
from datetime import date, datetime, UTC

__all__ = [
    "agora_utc",
    "utc_from_ts",
    "ts_from_dt",
    "data_hoje_brt",
]


def agora_utc() -> float:
    """Relógio de expiração: agora em **UTC-epoch (float unix, segundos)**.

    É o ``time.time()`` puro — já UTC por definição, não depende do fuso da
    máquina nem do ambiente. Usar em vez de ``datetime.now()`` para qualquer
    TTL/expiração/estocagem interna.
    """
    return time.time()


def utc_from_ts(ts: float | int) -> datetime:
    """Epoch (segundos) → ``datetime`` **aware UTC** (para exibir/derivar).

    Aceita int (linhas legado do cache) ou float (gravadas a partir de UT-2).
    O resultado SEMPRE tem ``tzinfo=UTC`` — nunca devolver naive daqui.

    UTC-2: sem consumidor de produção no momento — helper público para
    chamadores futuros (mantido por contrato do módulo, coberto por testes).
    """
    return datetime.fromtimestamp(float(ts), tz=UTC)


def ts_from_dt(dt: datetime) -> float:
    """``datetime`` → epoch (segundos, float).

    - aware → converte corretamente para UTC;
    - naive → **assumido como UTC** (documentado): nunca interpretar naive
      como local, que é exatamente a armadilha que este módulo elimina.
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


def data_hoje_brt() -> date:
    """Data de calendário **local (BRT)** do dia — só DATA, sem hora.

    Decisão documentada: as datas de usuário no FindBus são o "hoje" do
    viajante no fuso dele (Brasil). Para manter o pipeline determinístico e
    testável, toda a obtenção de "data de calendário local" passa por aqui;
    o restante do pipeline trata essas datas como ``date`` puro (chave do
    cache em isoformat) e expirações como UTC-epoch (ver módulo docstring).

    ``date.today()`` já é a data local da máquina; este wrapper existe para
    (a) centralizar a decisão, (b) dar um nome com a regra de negócio no
    docstring e (c) ser um único ponto de monkeypatch em testes.
    """
    return date.today()

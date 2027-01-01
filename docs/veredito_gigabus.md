# Veredito GigaBus (gigabus.com.br) — T16

Data: 2027-01-01 · Status: **NÃO IMPLEMENTÁVEL (domínio inexistente / sem presença BR)**

## Critério da onda

Se houver BFF clara com payload de amostra → implementar fonte nova
(`*_bff.py` + scraper + config + teste hermetico). Se não → registrar veredito
documentado. Este é o caso.

## Evidências

- **Domínio não resolve.** `gigabus.com.br` e `www.gigabus.com.br` → NXDOMAIN
  (confirmado via DNS-over-HTTPS do Google em 2027-01-01: `Status=3`, sem
  resposta A).
- **Zero captura no Wayback Machine** (`web.archive.org/cdx`,
  `url=gigabus.com.br/*` → 0 registros): o domínio nunca serviu conteúdo
  publicamente.
- **A GigaBus real é um agregador latino-americano, não brasileiro.** A marca
  "GigaBus" opera em `gigabus.com` (Argentina, México, Peru, Colômbia) e não
  tem operação de ônibus **no Brasil**. Os domínios por país (`gigabus.com.ar`,
  `gigabus.com.mx`) também não resolvem; a plataforma usa o domínio raiz
  multi-país, que não atende o mercado BR.
- Conclusão: **não existe BFF brasileira para espelhar**, e qualquer "fonte"
  apontaria para fora do Brasil (sem rotas/horários úteis ao grafo FindBus,
  que é local-first).

## O que NÃO foi feito (de propósito)

- Sem `src/scrapers/gigabus_bff.py`, sem registro em `config/default_settings.yaml`,
  sem `PROVIDER_CLASSES` em `backend/main.py` — a fonte simplesmente não existe
  para o projeto. Adicioná-la apontando para `gigabus.com` (não BR) violaria o
  escopo local-first do FindBus e produziria resultado fora do país.

## Revisão futura

Se GigaBus lançar uma operação no Brasil (domínio `.com.br` resolvendo + BFF
com horários), reabrir T16 com a mesma metodologia de T15
(`docs/recon_queropassagem.md` como template).

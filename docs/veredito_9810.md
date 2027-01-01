# Veredito 98,10 / 9810 (9810.com.br) — T17

Data: 2027-01-01 · Status: **NÃO IMPLEMENTÁVEL (domínio inexistente)**

## Critério da onda

Se houver BFF clara com payload de amostra → implementar fonte nova
(`*_bff.py` + scraper + config + teste hermetico). Se não → registrar veredito
documentado. Este é o caso.

## Evidências

- **Domínio não resolve.** `9810.com.br`, `www.9810.com.br` e variantes
  (`98-10.com.br`, `98.10.com.br`, `9810bus.com.br`, `9810passagens.com.br`)
  → todos NXDOMAIN / sem resposta A (DNS-over-HTTPS do Google, 2027-01-01,
  `Status=3`). Não há um único TLD brasileiro de "9810" que sirva conteúdo.
- **Zero captura no Wayback Machine** para `9810.com.br` (e `www`): o domínio
  brasileiro nunca existiu publicamente. (O `9810.com` de 2002–2003 que
  aparece no archive é um `.com` de outro contexto, não é o buscador BR e
  hoje não resolve.)
- **Sem BFF para espelhar.** Sem site vivo, não há XHR/bundle para recon
  offline nem payload de amostra — o pré-requisito da implementação
  (endpoint com horários) é inexistente.

## O que NÃO foi feito (de propósito)

- Sem `src/scrapers/novai_bff.py` (ou `9810_bff.py`), sem registro em
  `config/default_settings.yaml`, sem entrada em `PROVIDER_CLASSES` em
  `backend/main.py`. A fonte não é adicionada ao projeto.

## Revisão futura

Se "98,10" for na verdade um buscador cujo domínio brasileiro está sob outro
nome (o task map cita `9810.com.br`, que não resolve), reabrir T17 com o
domínio correto confirmado + a mesma metodologia de T15
(`docs/recon_queropassagem.md` como template). O veredito de hoje se sustenta
na evidência concreta: **o domínio especificado não existe**.

# Recon Viacao Costa Verde — BFF descoberta (onda R1)

Data: 2027-01-02 · Status: **VEREDITO: `sem_venda_online`** — o domínio oficial
da marca (`viajacostaverde.com.br`, titular VOETUR TURISMO E REPRESENTACOES
LTDA) está registrado mas **NÃO está no ar** (zero registros DNS, zero captura
no Wayback); o site vivo do grupo (Voetur) é uma agência de viagens
corporativas sem venda de passagens de ônibus e sem BFF de rotas/preços.

## Validação do domínio (a dica era genérica)

A dica da onda era "Viacao Costa Verde (GO, DF, BA, norte SP)" — sem domínio.
Validação real (whois registro.br porta-43 + DNS-over-HTTPS Google,
2027-01-02):

- **`viajacostaverde.com.br`** — o único domínio que casa com o nome da
  operadora. Whois: `owner: VOETUR TURISMO E REPRESENTACOES LTDA`
  (CNPJ 01.017.250/0001-05), criado **2025-03-17**, expira 2027-03-17,
  NS `a.auto.dns.br`/`b.auto.dns.br` (= delegação padrão do registro.br,
  sem nameserver próprio). DoH: **nenhum registro A/AAAA/CNAME/MX** —
  o domínio não resolve nem `www`. Wayback CDX: **0 capturas** — nunca
  serviu conteúdo publicamente. → **registro "guardado" (2025), site jamais
  publicado.**
- **`costaverde.com.br`** — desvio de caminho: titular é pessoa física
  (JOAO EUGENIO ALVES FERREIRA, Locaweb, criado 2018); Wayback mostra um
  portal de turismo de SC (pousadas/passeios de Santa Esmeralda) de
  1999–2003; hoje só 404 de parking ("Domínio não encontrado"). Sem
  relação com ônibus.
- **`voetur.com.br` / `www.voetur.com.br`** — 301 → **`voeturviagens.com.br`**
  (Cloudflare `104.21.88.229`/`172.67.153.182`; o target Hostinger
  `177.104.186.231`). O site vivo do grupo Voetur.

CNPJ do titular (fonte cnpj.biz, dump em
`data/debug_recon_costa_verde/cnpj_voetur_summary.txt`):
**VOETUR TURISMO E REPRESENTACOES LTDA** — fundação **1984-10-31**, Brasília
(DF), CNAE principal **79.11-2-00 (agências de viagens)** + CNAEs secundários
de agenciamento/venda de passagens aéreas, reserva de hotel, "agência de
empresa estrangeira de venda de passagens" — perfil de **TMC/agência
corporativa, não de transportador rodoviário** (nenhum CNAE 49.2x).

## O que há no site vivo (e o que ele NÃO é)

`voeturviagens.com.br` = WordPress ("Voetur Viagens", "Viagens Corporativas",
"uma das 5 maiores agências corporativas do país"). Verificado:

- Home + `/acesso-aos-sistemas/` + `/mobilidade/`: só navegação de TMC
  (corporativo, eventos, mobilidade corporativa, Payfly) — **zero menção a
  "Costa Verde"**, a "ônibus" como modalidade de venda, a Goiânia/BA; a
  busca interna `?s=bus` devolve só posts do blog (viagens corporativas).
- API REST pública existe (`/wp-json/`, WP padrão: `wp/v2/posts`, `pages`,
  `search`...) — mas é **conteúdo de blog/páginas, não dados de
  rotas/horários/preços**: `GET /wp-json/wp/v2/routes` → 404
  `rest_no_route`. **Não há BFF de passagens para espelhar.**
- O "acesso aos sistemas" é portal com login de clientes corporativos
  (`corporativo.portalvoetur.com.br` legado — também fora do ar; Wayback
  2011–2016 mostra o antigo sistema ticketing em ASP `voetur.com.br/001/*.asp`,
  morto; a última captura viva é blog WordPress).

## Por que não foi possível confirmar a marca "Costa Verde" no ar

Todos os buscadores disponíveis a partir desta rede estão bloqueados p/ IP de
datacenter nesta sessão (evidência salva): Google → shell JS
(`enablejs`, 0 links externos), Bing → SERP "lixo" (resultados de query
alheia — bot-wall), DuckDuckGo html/lite → anomaly (202), Yandex → captcha,
Mojeek/Ecosia → 403, instâncias SearXNG → 403/Anubis/timeout. Consequência
honestamente registrada: **não foi possível varrer a web por "Viacao Costa
Verde" além de quemis/DNS/Wayback**; se a marca tivesse site em um domínio
que não acesse o nome (ex.: `costaverde.com.br.br`-alvo, subdomínio de
agregador, app-only), este recon não a veria. O que se sustenta com
evidência dura é o negativo: o domínio registrado da marca não existe no ar
e o grupo dono (Voetur) não expõe venda de passagens de ônibus.

## Registro de requests vivos (transparência do teto de sonda)

Teto da onda: ~15 p/ família do site-alvo. Conte real (só voetur
com.br/voeturviagens.com.br, ritmo 2–3s, zero burst): home via redirect (1) ·
home voeturviagens (2, +1 via WebFetch) · `/acesso-aos-sistemas/` (3) ·
`/mobilidade/` (4) · `/wp-json/` (5) · `/?s=bus` (6) ·
`/wp-json/wp/v2/routes` 404 (7) · 2 páginas Facebook (ViacaoCostaVerde inexistente
+ Grupo-Voetur, contexto de grupo) (8–9). **Total 9/15.** Fora do teto
(infraestrutura, não o site-alvo): whois43 ×10 domínios, DoH ×~12, Wayback
CDX/fetch ×6, buscadores (não contam com o alvo).

## Artefatos de sonda (debug, gitignored — `data/debug_recon_costa_verde/`)

- `whois43_viajacostaverde_com_br.txt` — **o whois da marca** (titular
  Voetur, criado 2025-03-17, status published)
- `whois43_*.txt` (10 domínios) — os candidatos restantes não registrados
- `home_voetur.html` — home do voetur.com.br (o redirect)
- `cnpj_voetur_cnpjbiz.html` + `cnpj_voetur_summary.txt` — CNAE do titular
  (79.11-2-00 agência de viagens)
- `wayback_voetur_2014_home.html` — "Grupo Voetur" (links p/
  voeturconsolidadora/operadora/taxiaereo/vipserviceclub + antigo ticketing
  ASP `001/*.asp`)
- `google_cv.html`/`bing_cv*.html`/`ddg_*`/`yandex_cv.html`/`searx_0.html`
  — evidência do bot-wall dos buscadores (para o registro acima)
- scripts de sonda: `recon_cv_search.py` (DDG), `recon_cv_bing.py`,
  `recon_cv_google.py` (gbv=1), `recon_cv_probe.py` (candidatos + DNS),
  `recon_cv_whois43.py` (whois porta-43), `recon_cv_generic.py`,
  `recon_cv_multi.py`/`recon_cv_search2.py` (buscadores)

## Decisões de implementação (para a onda R1)

- **Nenhuma.** Sem venda online viva não há BFF p/ espelhar nem browser p/
  fallback: não se cria `costa_verde_bff.py`, não se adiciona a `config`
  nem `PROVIDER_CLASSES` (mesma postura dos vereditos
  `docs/veredito_9810.md` e `docs/veredito_gigabus.md`).
- **Reabertura sugerida:** o domínio `viajacostaverde.com.br` expira em
  **2027-03-17** (janela de ~2 meses) — re-checar DNS/whois nesse intervalo:
  se o grupo publicar o site antes, rodar o mesmo protocolo de recon desta
  onda (bundle offline + sonda viva) com o template
  `docs/recon_queropassagem.md`. Alternativa de cobertura do tronco
  GO↔DF↔norte-SP: conferir se a frota Costa Verde sai por alguma plataforma
  white-label já mapeada (JCA `api.jcatlm.com.br` — ver
  `docs/recon_expresso_do_sul.md` — cobre SP/PR/RS/SC/MG, **não** GO/DF/BA).

## VEREDITO: `sem_venda_online`

Marca localizada pelo seu domínio registrado (titular = Voetur Turismo e
Representações, agência de viagens de Brasília, CNAE 79.11), mas:
(a) `viajacostaverde.com.br` sem registros DNS, sem Wayback, site jamais
publicado; (b) o site vivo do grupo é TMC corporativo (WordPress) sem
modalidade de ônibus e sem API de rotas/preços; (c) nenhum domínio
candidato alternativo resolve; (d) página de Facebook da marca inexistente.
**Não existe venda online para raspagem e, consequentemente, nenhum
endpoint BFF/XHR para o padrão da casa.** Cobertura GO/DF/BA do tronco
precisa vir de outro alvo (plataforma white-label do circuito ou
operadora com site vivo).

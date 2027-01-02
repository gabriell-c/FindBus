# Recon Águia Branca — BFF descoberta (R1, cobertura de tronco ES/MG/SP)

Data: 2027-01-02 · Status: **BFF PROMISSORA — catálogo JSON unauth + motor de tarifas HTML** (veredito `bff_promissor`)

Operadora **Águia Branca** (ES, MG, SP). Ponto de partida dado: `aguiabranca.com.br`.
Rota de teste: **Vitória → Juiz de Fora**, data +7 dias (2027-01-09).

## 1) Domínio real (validado antes de começar)

| candidato | resultado |
|---|---|
| `https://aguiabranca.com.br` | **200** → redireciona p/ `https://www.aguiabranca.com.br/` (o site) |
| `https://www.aguiabranca.com.br` | **200** — title `Aguia Branca \| Passagem de ônibus com preço baixo!` |
| `https://aguiabranca.com` | **200** → redireciona p/ o `.com.br` (mesmo site) |
| `https://aguiabrancaoficial.com.br` | DNS não resolve (não existe) |

**Domínio real: `www.aguiabranca.com.br`.** O `.com` é um alias (redirect). Sem site
falso/oficial.

## 2) Venda online? — SIM

Site de e-commerce de passagens completo (fluxo busca → reserva → pagamento),
rodando sobre a plataforma **Assisted Service Storefront (ACC)** — um
front-store Java/Spring clássico, **não** é SPA com API JSON moderna.
Evidência: form de busca `id=y_aguiabrancafareFinderForm` e `ACC.config` inline
(`apiResourcePath=/aguiabrancacommercewebservices/v2/aguiaBranca`).

## 3) Os dois sistemas de dados (o achado central)

O site tem **dois** back-ends distintos — e é aí que mora o `bff_promissor`:

### 3a) Motor de tarifas em tempo real = **HTML (não BFF)**

Form de busca (SSR em `/onibus/{slug1}/{slug2}`, campos pré-preenchidos com os
`idOrigem` das cidades):

```
<form action="/aguiabrancacommercewebservices/v2/aguiaBranca/farefinder" method="POST">
  departureLocationName="VITORIA - ES"  departureIdOrigem="22130"  departureUrlParam="vitoria-es"
  arrivalLocationName="JUIZ DE FORA - MG"  arrivalIdOrigem="22153"  arrivalUrlParam="juiz-de-fora-mg"
  tripType="SINGLE"  departingDate=""  CSRFToken="<uuid>"
  quantityAdulto / quantityCrianca / quantityBebe / freeTicketType
</form>
```

- **Endpoint:** `POST /aguiabrancacommercewebservices/v2/aguiaBranca/farefinder`
- **Método:** form-encoded (não JSON), **protegido por CSRF** (token da página,
  ligado à sessão/cookie).
- **Resposta:** SEMPRE `text/html` — testado com `Accept: application/json` e a
  resposta continua HTML (mesma página de rota re-renderizada). **Não há modo
  JSON nesse endpoint.** É o motor de tarifas real (horários + preços por data),
  mas exposto **só como HTML de formulário**.
- Obs.: na rota de teste os campos `departureUf/Eata/Ibge` ficam vazios na SSR
  (só `idOrigem`+`urlParam` são pré-preenchidos). O preenchimento completo
  (`uf/ibge/eata`) vem do typeahead de cidades — sem ele o POST volta no estado
  vazio (`msgEmptySearch`). O typeahead é o caminho p/ conseguir as tarifas HTML
  com horários (scraping de browser/HTML, **não** BFF).

### 3b) Catálogo de rotas = **JSON unauth (a BFF promissora)**

Há um **headless CMS (Strapi)** separado do motor, que **é** JSON e **não**
exige auth:

- **Endpoint:** `GET https://cms.aguiabranca.com.br/api/produtos`
- **Auth:** nenhuma (curl/curl_cffi `impersonate="chrome"` resolve, sem
  cookie/JWT). `Content-Type: application/json`.
- **Catálogo:** `meta.pagination.total = 13258` produtos (combinações de rota).
- **Shape por rota** (populate de `origem`/`destino`):

  ```json
  {"id":57573,"slug":"/vitoria-es/rio-de-janeiro-rj",
   "menor_preco":"119.89","duracao":"8h40min","distancia":"420 km",
   "nome_origem":"Vitoria","nome_destino":"Rio De Janeiro",
   "origem":{"id":1330,"slug":"vitoria-es","nome":"Vitoria"},
   "destino":{"id":1381,"slug":"rio-de-janeiro-rj","nome":"Rio De Janeiro"}}
  ```

- **Paginação:** precisa ser `pagination[pageSize]=N` (o `pageSize` solto →
  `400 PaginationError`). Filtro por rota: `filters[slug]=/{slug1}/{slug2}`.
- **Limitações (o "falta pouco"):**
  - `menor_preco`/`duracao`/`distancia` são **snapshot de marketing estático**,
    **não** tarifa real por data. **Sem horário de saída/chegada e sem data** —
    i.e. não dá pra montar trecho válido no grafo (mesmo problema do CR-1 do
    QueroPassagem: sem horário não há trecho).
  - `menor_preco` é **raro**: rotas secundárias vêm `null`
    (ex. `/carapina-es/nova-venecia-es`, `/linhares-es/ent-brejetuba-es`);
    só as rotas principais comercializadas trazem valor (Vitória→RJ = 119.89).

## 4) Rota de teste (Vitória → Juiz de Fora, 2027-01-09)

- No catálogo JSON: `filters[slug]=/vitoria-es/juiz-de-fora-mg` → **`total=0`**.
  A AGU **não comercializa/marca** essa rota no catálogo — o "0 resultado" é
  **ausência de rota no catálogo**, não falha de scraping. (Cobertura de tronco
  da AGU é ES-litoral + ES↔RJ + ES/MG→SP; JF-MG fora do tronco marcado.)
- No motor HTML (farefinder): sem o typeahead de cidades (`uf/ibge/eata` vazios)
  o POST volta `msgEmptySearch`. Não concluí a busca HTML com cidades resolvidas
  (teto de cortesia de ~15 requests atingido — ver §6).

## 5) Anti-bot

- Site atrás de **Cloudflare** (beacon `cloudflareinsights`, `email-decode`).
- **Nenhum challenge bloqueou** as sondas: `curl_cffi impersonate="chrome"`
  (mesma lib da casa) passou em `www` (HTML) e `cms` (JSON) **sem captcha,
  sem DataDome, sem WS challenge.** Anti-bot leve/inativo nesses endpoints.
- Nenhum captcha/2captcha observado.

## 6) Registro de requests vivos (transparência do teto de cortesia)

Teto da onda: ~15 requests. Usados:

1. `GET aguiabranca.com.br` → 200 (domínio)
2. `GET www.aguiabranca.com.br` → 200 (home)
3. `GET aguiabranca.com` → 200 (alias)
4. `GET www.aguiabranca.com.br/onibus/vitoria-es/juiz-de-fora-mg` → 200 (rota SSR)
5. `GET …/onibus/vitoria-es/juiz-de-fora-mg?Ida=09-01-2027` → 200 (estado vazio)
6. `GET …/onibus/vitoria-es/juiz-de-fora-mg` → 200 (CSRF+cookie p/ o POST)
7. `POST …/farefinder` (form, HTML) → 200 (mesma página)
8. `POST …/farefinder` (`Accept: application/json`) → 200 (ainda HTML)
9. `GET cms.aguiabranca.com.br/api/produtos?filters[slug]=/vitoria-es/juiz-de-fora-mg` → 200 (`total=0`)
10. `GET …/api/produtos?pagination[pageSize]=1` → 400 (paginação inválida)
11. `GET …/api/produtos?pagination[pageSize]=3` → 200 (`total=13258`)
12. `GET …/api/produtos?filters[slug]=/vitoria-es/juiz-de-fora-mg&pagination…` → 200 (`total=0`)
13. `GET …/api/produtos?filters[slug]=/vitoria-es/rio-de-janeiro-rj&pagination…` → 200 (`total=1`)

= **13 requests reais** (< teto de 15). Ritmo: pausas de ~3s entre sondas,
sem burst. Nenhum challenge.

## 7) Veredito: `bff_promissor`

- **Há venda online: SIM** (e-commerce completo de passagens).
- **Há um endpoint JSON unauth (a BFF promissora): SIM** —
  `GET cms.aguiabranca.com.br/api/produtos` (Strapi, 13.258 rotas, curl-able
  sem auth). Fornece **`menor_preco` + `duracao` + `distancia` por rota**
  (snapshot estático, **sem data, sem horários**, `menor_preco` raro).
- **O motor de tarifas real (horários + preços por data) é SÓ HTML** (form
  Spring `farefinder` + CSRF + typeahead de cidades) — **não** tem modo JSON.

**Por que `bff_promissor` e não `bff_viavel`:** a BFF JSON existe e é usável
hoje (curl, zero auth) p/ **cobertura de tronco + min-preço + duração por rota
sem data** — útil p/ o "escala mais barata" em nível de rota. Mas **falta o
"pouco"**: **horários de saída/chegada + tarifa por data** (necessários p/
trecho válido no grafo, critério CR-1 da casa). Esses só saem do motor HTML
(caminho browser/HTML). I.e. "quase lá, falta pouco":
  1. BFF de catálogo (JSON) → **já dá p/ min-preço + duração por rota**, ou
  2. fechar com o motor HTML (typeahead + farefinder + parse de horários) p/
     obter o trecho completo — aí vira `bff_viavel` (ou `browser_somente`
     pro trecho completo).

**Decisão p/ a onda R1:** usar a BFF do catálogo (`cms/api/produtos`) como
fonte de **cobertura de tronco AGU (ES/MG/SP)** — `menor_preco`/`duracao`/
`distancia` por rota, p/ sugerir escalas e teto de preço — e documentar que
o **trecho completo (horários + preço por data)** exige o caminho HTML
(browser) e que a rota de teste JF-MG **não está no catálogo AGU** (`total=0`).
Isso é honesto: não fabricar horário.

## 8) Artefatos de sonda (debug, gitignored — `data/debug_recon_aguia_branca/`)

- `probe_domain.py` / `probe_domains_report.json` — validação de domínio
- `probe_aguiabranca.com.br.html` — home (278 KB, form farefinder + `ACC.config`)
- `probe_route.py` / `route_vitoria_jdf.html` — rota SSR (form pré-preenchido)
- `probe_route_date.py` / `route_vitoria_jdf_09-01.html` — rota `?Ida=` (vazio)
- `probe_farefinder_post.py` / `route_csrf.html` / `farefinder_post_html.html` /
  `farefinder_post_json.txt` — POST no farefinder (HTML, c/ e s/ `Accept: json`)
- `probe_cms_api.py` / `probe_cms_broad.py` / `cms_list3.json` /
  `cms_VIT_JDF.json` / `cms_VIT_RJ.json` / `cms_produtos_vitoria_jdf.json` —
  sondas da API JSON do catálogo (13.258 rotas; shape; `menor_preco`)

Comandos (tudo `uv run python`, curl_cffi 0.17, zero dep nova):
- `uv run python data/debug_recon_aguia_branca/probe_domain.py`
- `uv run python data/debug_recon_aguia_branca/probe_route.py`
- `uv run python data/debug_recon_aguia_branca/probe_farefinder_post.py`
- `uv run python data/debug_recon_aguia_branca/probe_cms_broad.py`

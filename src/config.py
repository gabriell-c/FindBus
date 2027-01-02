import os
from pathlib import Path

import yaml
from pydantic import BaseModel
from pydantic_settings import BaseSettings

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE_DIR / "config" / "default_settings.yaml"


# A seção `app.*` (name/version/language/debug) existia no yaml, mas nunca
# teve consumidor no repo (chave morta) — removida. Se um dia for preciso,
# recriar junto com o primeiro real leitor.


class ScrapingConfig(BaseModel):
    # Consumidos pelo safe_search do backend (timeout por tentativa / nº de
    # retries) e pelo HTTP próprio de queropassagem. O default 45s no yaml
    # reflete o comportamento de sempre do /api/search (não é 30: era drift).
    timeout_seconds: int
    retry_count: int
    # Prazo global da fase de fontes diretas no /api/search (BE-1): no
    # estouro, devolve o que já voltou + aviso — a busca não passa disso.
    search_deadline_seconds: int = 240
    # TTL do cache de scrapers, em HORAS (unidade explícita no nome do campo;
    # o yaml lê `cache_ttl_hours: 6` e não pode renomear sem quebrar a carga).
    # O cache converte para segundos e grava a expiração como UTC-epoch (float
    # unix, ver src/utc.py e src/cache/sqlite_cache.py) — independente de fuso.
    cache_ttl_hours: int
    browser_profile_dir: str = "data/browser_profile"
    human_delay_min_seconds: float = 3.0
    human_delay_max_seconds: float = 8.0
    max_searches_per_hour: int = 30
    # Ciclo diário: janela "muda" em que humanos não buscam passagem
    quiet_hours_start: int = 1
    quiet_hours_end: int = 6
    # Pausa de "café" entre rajadas de buscas
    coffee_break_every: int = 8
    coffee_break_min_minutes: float = 2.0
    coffee_break_max_minutes: float = 5.0
    # CI: quando true, o pacer não espera (horas mudas/café/teto/gap) — usado
    # em testes de rede real no CI. Default false mantém o ritmo humano em produção.
    pacing_disabled: bool = False
    # Q6/PF-1: no cache-miss, as fontes diretas rodam em paralelo
    # (asyncio.gather no backend); fontes de browser seguem o semaphore.
    # false volta ao comportamento sequencial antigo (flag de rollback).
    parallel_sources: bool = True


class HarvestSource(BaseModel):
    """Fonte de proxies grátis. ``scheme`` é http ou socks5 (viram a URL da saída)."""
    url: str
    scheme: str = "http"


class StealthConfig(BaseModel):
    """Sistema anti-detecção: pool de saídas grátis + identidades sintéticas + rotação."""
    enabled: bool = True
    # (a chave `pool_size` era morta — nunca teve consumidor no repo: removida;
    # o tamanho efetivo do pool é conduzido pela colheita + validação + GC do
    # exit_pool, não por uma meta de tamanho no yaml)
    min_valid_pool: int = 4
    pool_refresh_minutes: int = 30
    pair_max_uses: int = 5
    cooldown_minutes: int = 10
    blacklist_minutes: int = 60
    suspicious_threshold: float = 0.6
    identity_retire_challenges: int = 3
    max_pool_age_hours: int = 48
    # headed=True abre o browser com janela visível (interativo, na sua máquina)
    headed: bool = False
    # Captcha solver opcional (free tier). Vazio = só detecta e rotaciona.
    captcha_solver: str = ""
    captcha_api_key_env: str = "CAPTCHA_API_KEY"
    direct_ip_fallback: bool = True
    validator_url: str = "https://www.clickbus.com.br/onibus"
    validator_timeout_s: float = 8.0
    # T13 (validação multi-alvo): alvos de validação das saídas, 1 por
    # família BFF — uma saída só é confiável p/ todas as fontes se alcança
    # as famílias diferentes (um proxy que só passa no clickbus não serve
    # pra BFF do flixbus). Endpoints escolhidos: 1 web (clickbus, o de
    # sempre) + 2 APIs BFF (autocomplete público do FlixBus e stops da
    # plataforma10 — os mesmos que as BFFs consomem, resposta 200
    # esperada). Lista vazia no yaml -> volta ao alvo único legado
    # (validator_url acima).
    validator_urls: list[str] = [
        "https://www.clickbus.com.br/onibus",
        "https://global.api.flixbus.com/search/autocomplete/cities?q=sao-paulo",
        "https://p10-stops-api-net.prd.plataforma10.com/stops/stops/search?term=sao-paulo&idCountry=4",
    ]
    # T13: mínimo de alvos que a saída precisa passar p/ pontuar (clamp na
    # lista: com menos alvos, exige todos). Default 2 de 3 = meia-confiança
    # (score 0.67) p/ proxy que atinge 2 das 3 famílias.
    validator_min_passes: int = 2
    harvester_sources: list[HarvestSource] = [
        HarvestSource(url="https://api.proxyscrape.com/v3/free-proxy-list/get?request=displayproxies&proxyFormat=protocolless&proxyType=4&limit=300", scheme="http"),
        HarvestSource(url="https://api.proxyscrape.com/v3/free-proxy-list/get?request=displayproxies&proxyFormat=protocolless&proxyType=5&limit=300", scheme="socks5"),
        # redundância de fonte: v4 devolve a mesma lista que v3, mas em
        # endpoint separado (se um morrer, o outro segue vivo)
        HarvestSource(url="https://api.proxyscrape.com/v4/free-proxy-list/get?request=displayproxies&proxyFormat=protocolless&proxyType=4&limit=300", scheme="http"),
        # listas GitHub mantidas (texto puro, 1 proxy por linha)
        HarvestSource(url="https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt", scheme="http"),
        HarvestSource(url="https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/socks5.txt", scheme="socks5"),
    ]


class RulesConfig(BaseModel):
    min_connection_minutes: int
    max_connection_minutes: int
    max_hub_radius_km: int
    max_hub_results: int
    max_route_deviation_factor: float
    min_savings_percentage: float
    min_savings_brl: float
    # População mínima para uma cidade entrar como hub (escalada p/ rotas longas).
    min_population_for_hub: int = 60_000


class SourceConfig(BaseModel):
    enabled: bool
    priority: int


class SourcesConfig(BaseModel):
    clickbus: SourceConfig
    buser: SourceConfig
    flixbus: SourceConfig
    queropassagem: SourceConfig
    deonibus: SourceConfig
    buson: SourceConfig
    blablacar: SourceConfig
    busbud: SourceConfig


class OperadoraConfig(BaseModel):
    """Onda R1 (2027-01): registro de operadora da BFF generica orientada a
    config (``src/scrapers/operadora_bff.py``) — os campos por plataforma são
    opcionais; o fetch valida o que a plataforma exige (devolve None honesta
    quando falta). As 8 fontes de ``sources:`` seguem inalteradas.

    Recon de referencia (``docs/``): ``recon_expresso_do_sul.md``,
    ``recon_viacao_1001.md``, ``recon_cometa.md`` (plataforma JCA/Wemobi,
    1 API por ``company_id``), ``recon_guaira.md`` (white-label ClickBus,
    ``clientId`` proprio) e ``recon_aguia_branca.md`` (catalogo sem horarios).
    """
    # "jcatlm" | "clickbus_whitelabel" | "strapi_catalog"
    platform: str = "jcatlm"
    enabled: bool = True
    # False = operadora so de cobertura/min-preco por rota (sem horarios —
    # criterio CR-1 da casa; ex.: o catalogo da Águia Branca). O scraper
    # devolve [] honesto e não entra em busca de trechos.
    segments: bool = True
    # jcatlm (plataforma white-label JCA Holding — 1 API, 1 marca por company_id)
    company_id: int | None = None
    site_base: str | None = None       # skin AEM da marca (auth + deep-link)
    skin_path: str | None = None       # /content/jca/<slug>/pt-br
    results_path: str = "/resultado-de-busca"  # pagina de resultado da skin
    # clickbus_whitelabel (portal ClickBus da operadora — BFF v6, outro clientId)
    clickbus_client_id: int | None = None
    white_label_base: str | None = None
    # strapi_catalog (catalogo JSON unauth — cobertura de rota sem horarios)
    cms_base: str | None = None


class Settings(BaseSettings):
    scraping: ScrapingConfig
    rules: RulesConfig
    sources: SourcesConfig
    stealth: StealthConfig = StealthConfig()
    # R1: operadoras da BFF generica (secao aditiva — o yaml pode não ter a
    # chave; default vazio mantém o comportamento exato das 8 fontes).
    operadoras: dict[str, OperadoraConfig] = {}

    @classmethod
    def load_from_yaml(cls, yaml_file: Path = CONFIG_PATH) -> "Settings":
        if not yaml_file.exists():
            raise FileNotFoundError(f"Arquivo de configuração não encontrado em: {yaml_file}")
        with open(yaml_file, encoding="utf-8") as f:
            data = yaml.safe_load(f)
        settings_obj = cls(**data)
        # Override p/ CI: FINDBUS_PACING_DISABLED=1 desliga o ritmo humano do pacer,
        # evitando que testes de rede real bloqueiem horas na janela de horas mudas.
        if os.environ.get("FINDBUS_PACING_DISABLED") == "1":
            settings_obj.scraping.pacing_disabled = True
        return settings_obj


settings = Settings.load_from_yaml()

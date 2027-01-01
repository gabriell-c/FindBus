"""Mocks compartilhados p/ testar os scrapers Camoufox SEM browser real.

O idiom exercitado é o mesmo nos 4 scrapers (flixbus/deonibus/blablacar/buson):
``Camoufox(**launch_opts) -> fox.start() -> fox.browser ->
browser.new_context(**kwargs) -> context.add_init_script(...) ->
context.new_page()``. ``mock_camoufox`` devolve o trio mockado para o caller
fazer ``patch("src.scrapers.<mod>.Camoufox", return_value=fox)`` e inspecionar
as chamadas de contexto (SCR-P3/P4).

``make_identity`` gera uma identidade fixa (determinística, sem gravar nada em
data/stealth_state) e ``FakeSession`` é um SearchSession de papel: sai de
proxy, reporta numa lista. Com ``page`` (``mock_stealth_page``) ela também
expõe ``browser()`` — mesmo contrato do ``SearchSession.browser()`` — pra
exercer os caminhos patchright (ClickBus/Buser, SCR-P1) sem browser real.
"""
from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import MagicMock

from src.scrapers.stealth.identity import IdentityBundle


def make_identity(seed: int = 4242) -> IdentityBundle:
    return IdentityBundle(
        seed=seed,
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        browser="chrome",
        platform="windows",
        viewport_width=1920,
        viewport_height=1080,
        locale="pt-BR",
        languages=["pt-BR", "pt", "en-US", "en"],
        timezone="America/Sao_Paulo",
        webgl_vendor="Google Inc. (Intel)",
        webgl_renderer="ANGLE (Intel, Intel(R) UHD Graphics 630 Direct3D11 vs_5_0 ps_5_0)",
        sec_ch_ua='"Google Chrome";v="131"',
        sec_ch_ua_platform='"Windows"',
        device_memory=8,
        hardware_concurrency=8,
    )


class FakeSession:
    """Sessão falsa no formato do SearchSession (subset que os scrapers usam).

    Sem ``page`` (padrão): só o caminho Camoufox. Com ``page``
    (``mock_stealth_page``): expõe ``browser()`` — mesmo contrato do
    ``SearchSession.browser()`` — p/ os caminhos patchright (SCR-P1).
    """

    def __init__(self, identity: IdentityBundle | None = None,
                 exit_key: str = "1.2.3.4:8080", proxy_url: str | None = "http://1.2.3.4:8080",
                 page: MagicMock | None = None):
        self.exit_key = exit_key
        self.identity = identity
        self.proxy_url = proxy_url
        self.page = page
        self.reports: list[dict] = []
        self.browser_calls = 0

    @property
    def proxies(self) -> dict | None:
        if not self.proxy_url:
            return None
        return {"http": self.proxy_url, "https": self.proxy_url}

    def report(self, **kwargs) -> None:
        self.reports.append(kwargs)

    @contextmanager
    def browser(self):
        """Versão de papel do ``SearchSession.browser()``: contexto com ``new_page()``."""
        self.browser_calls += 1
        context = MagicMock()
        context.new_page.return_value = self.page
        yield context


def mock_stealth_page(html: str = "<html></html>",
                      raw_trips: list[dict] | None = None,
                      goto_status: int = 200,
                      page_url: str = "https://example.invalid/") -> MagicMock:
    """Page mockada estilo patchright p/ a passagem ``session.browser()``
    (caminho ClickBus/Buser), sem browser real nem rede.

    - ``page_url`` controla se o formulário "chegou a resultados" no
      ``_try_form_search`` (URL com ``/onibus/`` + ``departureDate``/``data=``);
    - ``page.evaluate`` devolve ``raw_trips`` (script de extração do Buser);
    - ``page.content`` devolve ``html`` (parser HTML/challenge do ClickBus) —
      p/ o fluxo de challenge, troque por ``MagicMock(side_effect=[...])``;
    - o caller pode fazer ``page.click`` lançar exceção p/ forçar o caminho
      "formulário falhou → deep-link".
    """
    page = MagicMock()
    page.url = page_url
    page.content = MagicMock(return_value=html)
    page.goto = MagicMock(return_value=MagicMock(status=goto_status))
    page.wait_for_timeout = MagicMock()
    page.evaluate = MagicMock(return_value=raw_trips)
    page.on = MagicMock()
    page.keyboard = MagicMock()
    page.mouse = MagicMock()
    return page


def mock_camoufox(page_html: str = "<html><body>ok</body></html>",
                  status: int = 200) -> tuple[MagicMock, MagicMock, MagicMock, MagicMock]:
    """Devolve (fox, browser, context, page) — tudo mock, sem rede/browser.

    O caller aplica: ``patch("src.scrapers.<mod>.Camoufox", return_value=fox)``.
    Para o fluxo de challenge (SCR-P6), troque ``page.content`` por um
    ``MagicMock(side_effect=[...])`` antes de rodar a passada.
    """
    page = MagicMock()
    page.content = MagicMock(return_value=page_html)
    page.goto = MagicMock(return_value=MagicMock(status=status))
    page.wait_for_timeout = MagicMock()
    page.evaluate = MagicMock(return_value=False)
    page.query_selector = MagicMock(return_value=None)
    page.keyboard = MagicMock()
    page.mouse = MagicMock()

    context = MagicMock()
    context.new_page = MagicMock(return_value=page)

    browser = MagicMock()
    browser.new_context = MagicMock(return_value=context)

    fox = MagicMock()
    fox.start = MagicMock()
    fox.browser = browser
    return fox, browser, context, page

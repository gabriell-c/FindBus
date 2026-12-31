"""Checagem de fluxo no Next 16 (webapp :3000 + API :8000 + cache seedeado).

Complementa ``tests/test_e2e_browser.py`` com as ressalvas da onda do Next 16:

* (a) busca válida pela UI produz resultados;
* (b) o botão "Cancelar busca" (P32) é visível durante o loading e o
  cancelamento leva ao estado "Busca cancelada" — a lentidão é forçada no
  browser (throttle de rede via CDP), com o backend real intacto;
* (c) ida & volta (P06) via DateGrid: a seção "Volta" aparece no DOM e o
  JSON do ``/api/search`` traz ``return_routes`` não vazia (cache seedeado,
  100% offline — ver ``tests/e2e_seed_cache.py``);
* (d) a11y: input de cidade com ``role=combobox`` + ``aria-expanded``
  (fechado e aberto), selects com ``aria-label``, Modal com ``role=dialog``.

Execução (com os dois servidores no ar — mesma stack do job ``e2e`` de
``.github/workflows/integration-daily.yml``)::

    uv run python tests/e2e_next16_flow_check.py

Screenshots: ``screenshots/e2e_next16_*.png`` (gitignored).
"""
import os
import re
import sys
import time
from pathlib import Path

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from playwright.sync_api import sync_playwright

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:3000")
SCREENSHOTS_DIR = PROJECT_ROOT / "screenshots"
SCREENSHOTS_DIR.mkdir(exist_ok=True)

FOUC_REMOVAL = """
document.querySelectorAll('style[data-next-hide-fouc], noscript[data-next-hide-fouc]').forEach(e => e.remove());
document.body.style.display = 'block';
"""

# Throttle de rede no browser (CDP, em kbit/s — unidade do CDP): alarga a
# janela de loading para o botão "Cancelar busca" (P32) ser observado com
# segurança, SEM tocar no backend (a lentidão é só da rede do browser).
_THROTTLE_KBIT = 50

FAILURES: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'OK' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILURES.append(label)


def shot(page, name: str) -> Path:
    path = SCREENSHOTS_DIR / f"{name}.png"
    page.screenshot(path=str(path), full_page=True)
    print(f"  [screenshot] {path.name}")
    return path


def new_page(context):
    page = context.new_page()  # viewport vem do context
    page.add_init_script(FOUC_REMOVAL)
    page.goto(FRONTEND_URL, wait_until="domcontentloaded", timeout=30000)
    wait_stable(page)
    return page


def wait_stable(page, max_wait=20000) -> None:
    """Mesmo critério de estabilidade dos testes browser (inputs + botões)."""
    deadline = time.time() + max_wait / 1000
    while time.time() < deadline:
        if page.locator("input").count() >= 2 and page.locator("button").count() >= 3:
            page.wait_for_timeout(500)
            if page.locator("input").count() >= 2 and page.locator("button").count() >= 3:
                print("  [OK] página estável")
                return
        page.wait_for_timeout(500)
    print("  [WARN] a página não estabilizou no tempo esperado")


def fill_cities(page, origin: str, destination: str) -> None:
    """Preenche origem/destino via setter nativo (mesmo padrão do teste browser)."""
    page.evaluate(
        """([o, d]) => {
            const inputs = document.querySelectorAll('input');
            const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
            if (inputs[0]) {
                setter.call(inputs[0], o);
                inputs[0].dispatchEvent(new Event('input', {bubbles: true}));
            }
            if (inputs[1]) {
                setter.call(inputs[1], d);
                inputs[1].dispatchEvent(new Event('input', {bubbles: true}));
            }
        }""",
        [origin, destination],
    )
    print(f"  [OK] cidades preenchidas: {origin} -> {destination}")


def click_search(page) -> None:
    page.locator('button:has-text("Buscar passagens")').click(timeout=15000)
    print("  [OK] 'Buscar passagens' clicado")


def wait_results(page, timeout_ms=90000) -> bool:
    try:
        page.locator('[data-testid="result-card"]').first.wait_for(timeout=timeout_ms)
        return True
    except Exception as exc:
        print(f"  [WARN] resultados não apareceram: {exc}")
        return False


def scenario_a_results_e_a11y(context) -> None:
    print("\n[a] Busca válida + a11y de inputs/selects/modal")
    page = new_page(context)

    combobox = page.locator('input[role="combobox"]').first
    check("input de cidade tem role=combobox", combobox.get_attribute("role") == "combobox")
    check(
        "input de cidade tem atributo aria-expanded",
        combobox.get_attribute("aria-expanded") in ("true", "false"),
        f"valor={combobox.get_attribute('aria-expanded')}",
    )
    # Abre o dropdown digitando e confere aria-expanded=true + listbox
    combobox.click()
    page.keyboard.type("Cur")
    page.wait_for_timeout(1500)  # debounce 200ms + busca de sugestões via rewrite
    check(
        "dropdown aberto → aria-expanded=true",
        combobox.get_attribute("aria-expanded") == "true",
        f"valor={combobox.get_attribute('aria-expanded')}",
    )
    listbox = page.locator('ul[role="listbox"]').first
    check("listbox de sugestões visível", listbox.count() > 0 and listbox.is_visible())
    shot(page, "e2e_next16_d_a11y_combobox")
    combobox.fill("")  # limpa; as cidades finais entram via fill_cities

    fill_cities(page, "São Paulo", "Curitiba")
    click_search(page)
    found = wait_results(page)
    cards = page.locator('[data-testid="result-card"]').count()
    check("busca válida produz resultados", found, f"cards={cards}")
    if found:
        shot(page, "e2e_next16_a_results")
        labels = [
            page.locator("select").nth(i).get_attribute("aria-label")
            for i in range(page.locator("select").count())
        ]
        check(
            "selects de ordenação/filtro têm aria-label",
            len(labels) >= 2 and all(lab for lab in labels),
            str(labels),
        )
        page.locator('[data-testid="result-card"] button:has-text("Ver Detalhes e Timeline")').first.click(timeout=15000)
        dialog = page.locator('[role="dialog"]').first
        check("Modal tem role=dialog e está visível", dialog.is_visible())
        check(
            "Modal tem aria-labelledby (título)",
            bool(dialog.get_attribute("aria-labelledby")),
            f"aria-labelledby={dialog.get_attribute('aria-labelledby')!r}",
        )
        check("botão de fechar do modal tem aria-label", page.locator('[role="dialog"] [aria-label="Fechar"]').count() > 0)
        shot(page, "e2e_next16_d_modal_a11y")
        page.locator('[role="dialog"] [aria-label="Fechar"]').click()
    page.close()


def wait_for_cancel_button(page, timeout_s=40) -> bool:
    cancel_btn = page.locator('button:has-text("Cancelar busca")')
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if cancel_btn.count() > 0 and cancel_btn.is_visible():
            return True
        page.wait_for_timeout(100)
    return False


def scenario_b_cancel(context) -> None:
    print("\n[b] 'Cancelar busca' visível durante o loading (P32)")
    page = new_page(context)
    fill_cities(page, "São Paulo", "Curitiba")

    cdp = context.new_cdp_session(page)
    cdp.send("Network.enable")
    cdp.send(
        "Network.emulateNetworkConditions",
        {
            "offline": False,
            "latency": 0,
            "downloadThroughput": _THROTTLE_KBIT,
            "uploadThroughput": _THROTTLE_KBIT,
        },
    )
    canceled_state = False
    for attempt in (1, 2):
        click_search(page)
        visible = wait_for_cancel_button(page)
        check(f"botão 'Cancelar busca' visível durante o loading (tent. {attempt})", visible)
        if visible:
            shot(page, "e2e_next16_b_cancel_button")
            try:
                page.locator('button:has-text("Cancelar busca")').first.click(timeout=8000)
                # estado de cancelado só é visível sem resultados na tela (página limpa)
                page.locator('text=Busca cancelada').first.wait_for(timeout=20000)
                canceled_state = True
                break
            except Exception as exc:
                print(f"  [WARN] o clique perdeu a janela de loading; refaz de estado limpo: {exc}")
        # estado limpo: a tela de 'Busca cancelada' exige results vazios
        page.goto(FRONTEND_URL, wait_until="domcontentloaded")
        wait_stable(page)
        fill_cities(page, "São Paulo", "Curitiba")
    check("cancelamento leva ao estado 'Busca cancelada'", canceled_state)
    shot(page, "e2e_next16_b2_canceled")
    # throughput -1 = sem limite (o método clearNetworkEmulation foi removido
    # do CDP recente; reenviar as condições com valores negativos desliga)
    cdp.send(
        "Network.emulateNetworkConditions",
        {
            "offline": False,
            "latency": 0,
            "downloadThroughput": -1,
            "uploadThroughput": -1,
        },
    )
    cdp.detach()
    page.close()


def scenario_c_return_flow(context) -> None:
    print("\n[c] Ida & volta (P06) via DateGrid + JSON return_routes")
    page = new_page(context)
    fill_cities(page, "São Paulo", "Curitiba")

    page.locator('button[role="switch"]').first.click()  # "Ida & volta"
    return_grid = page.locator('button:has-text("Data de volta")').first
    return_grid.wait_for(timeout=10000)
    check("DateGrid 'Data de volta' aparece com o switch ligado", return_grid.count() > 0)
    return_grid.click()
    page.locator('button:has-text("Amanhã")').first.click()  # return_date = amanhã (seedeado)

    captured: dict[str, object] = {}

    def on_response(resp):
        if resp.request.method == "POST" and "/api/search" in resp.url:
            try:
                body = resp.json()
                captured["return_routes"] = body.get("return_routes", [])
                captured["return_total"] = body.get("return_total")
            except Exception as exc:
                print(f"  [WARN] falha ao ler o JSON da resposta: {exc}")

    page.on("response", on_response)
    click_search(page)
    found = wait_results(page)
    check("busca ida & volta produz resultados de ida", found)

    volta = page.locator('section[aria-labelledby="secao-volta"]').first
    check("seção 'Volta' presente no DOM", volta.count() > 0 and volta.is_visible())
    if volta.count() > 0:
        text = volta.inner_text()
        m = re.search(r"(\d+)\s+rotas? de volta encontradas", text)
        check(
            "seção 'Volta' lista rotas de volta",
            bool(m),
            m.group(0) if m else text[:120].replace("\n", " "),
        )

    return_routes = captured.get("return_routes", [])
    return_total = captured.get("return_total")
    check(
        "JSON /api/search: return_total == len(return_routes) > 0",
        isinstance(return_total, int) and return_total == len(return_routes) and return_total > 0,
        f"return_total={return_total!r}",
    )
    if return_routes:
        first = return_routes[0]
        print(
            "  [info] 1ª rota de volta: "
            f"{first['origin']} -> {first['destination']} às {str(first['departure'])[:16]} "
            f"R$ {first['price_brl']:.2f} ({first['source']})"
        )
    if found:
        shot(page, "e2e_next16_c_return_voltas")
    page.close()


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 800})
        try:
            scenario_a_results_e_a11y(context)
            scenario_b_cancel(context)
            scenario_c_return_flow(context)
        finally:
            browser.close()

    print("\n" + "=" * 60)
    if FAILURES:
        print(f"[FAIL] {len(FAILURES)} verificação(ões) falharam: {FAILURES}")
        return 1
    print(f"[OK] todas as verificações passaram — screenshots em {SCREENSHOTS_DIR.name}/ (e2e_next16_*.png)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

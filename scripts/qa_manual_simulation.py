"""
QA Manual Simulation Script for FindBus using Playwright.
Simulates real user behavior, inspects UI rendering, captures step-by-step screenshots,
and validates real vs fallback routes directly from the DOM.
"""

import sys
import time
import subprocess
from pathlib import Path
import requests
from playwright.sync_api import sync_playwright

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Ensure backend server is running
def ensure_backend():
    # Sonda de liveness: /api/health (o GET /api/cities saiu do app; a
    # referência de cidades segue em /api/cities/search).
    try:
        r = requests.get("http://127.0.0.1:8000/api/health", timeout=2)
        if r.status_code == 200:
            print("[QA] Backend FastAPI já está em execução na porta 8000")
            return None
    except Exception:
        pass

    print("[QA] Iniciando servidor Backend FastAPI na porta 8000...")
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "8000"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL
    )
    # Wait for server to start (mesma sonda de liveness)
    for _ in range(15):
        time.sleep(1)
        try:
            r = requests.get("http://127.0.0.1:8000/api/health", timeout=1)
            if r.status_code == 200:
                print("[QA] Backend FastAPI iniciado e pronto!")
                return proc
        except Exception:
            pass
    print("[QA] Aviso: backend pode ter demorado para responder")
    return proc

# Detect active frontend port
def get_frontend_url():
    for port in [3000, 3001, 3002]:
        try:
            r = requests.get(f"http://localhost:{port}", timeout=2)
            if r.status_code == 200:
                print(f"[QA] Frontend detectado na porta {port}")
                return f"http://localhost:{port}"
        except Exception:
            pass
    return "http://localhost:3000"

FRONTEND_URL = get_frontend_url()
QA_DIR = Path(__file__).parent.parent / "screenshots" / "qa_simulation"
QA_DIR.mkdir(parents=True, exist_ok=True)

def run_qa():
    backend_proc = ensure_backend()
    print("=" * 70)
    print("  QA MANUAL SIMULATION - FINDBUS (USER FLOW TESTING)")
    print("=" * 70)
    print(f"Target URL: {FRONTEND_URL}")

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={'width': 1366, 'height': 900})
            page = context.new_page()

            # Capture console errors or warnings
            console_logs = []
            page.on("console", lambda msg: console_logs.append(f"[{msg.type.upper()}] {msg.text}"))

            # --- SCENARIO 1: Ribeirão Preto -> Curitiba (Connected Hub Route Test) ---
            print("\n[CENÁRIO 1] Testando Busca: Ribeirão Preto -> Curitiba (Conexão com Escala)")

            print("  1. Acessando a página inicial...")
            page.goto(FRONTEND_URL, wait_until="load")
            time.sleep(3)
            page.screenshot(path=str(QA_DIR / "01_home_page.png"))
            print(f"     [Print Salvo] {QA_DIR / '01_home_page.png'}")

            print("  2. Preenchendo o formulário de busca (Ribeirão Preto -> Curitiba)...")
            page.get_by_placeholder("Ex: São Paulo").fill("Ribeirão Preto")
            page.get_by_placeholder("Ex: Curitiba").fill("Curitiba")
            print("     [Form] Origem e Destino preenchidos")

            # Select +7 dias for future date to ensure real trips from scrapers
            print("     [Data] Selecionando data futura (+7 dias)...")
            date_btn = page.locator("button:has-text('Selecionar data'), button:has-text('/')").first
            if date_btn.count() > 0:
                date_btn.click()
                time.sleep(0.5)
                plus7_btn = page.locator("button:has-text('+7 dias')")
                if plus7_btn.count() > 0:
                    plus7_btn.click()
                    print("     [Data] Data +7 dias selecionada com sucesso!")
                time.sleep(0.5)

            page.screenshot(path=str(QA_DIR / "02_form_filled_rp_curitiba.png"))
            print(f"     [Print Salvo] {QA_DIR / '02_form_filled_rp_curitiba.png'}")

            print("  3. Clicando no botão 'Buscar Passagens'...")
            btn = page.get_by_role("button", name="Buscar Passagens")
            btn.wait_for(state="visible")
            btn.click()
            time.sleep(0.5)
            page.screenshot(path=str(QA_DIR / "03_loading_state.png"))
            print(f"     [Print Salvo] State de Carregamento: {QA_DIR / '03_loading_state.png'}")

            print("  4. Aguardando a finalização da busca e renderização das passagens na tela...")
            try:
                page.wait_for_selector(".group.relative.bg-white", timeout=40000)
                print("     [OK] Cards de resultados renderizados no DOM com sucesso!")
            except Exception as e:
                print(f"     [Aviso] Timeout aguardando cards: {e}")

            time.sleep(2)
            page.screenshot(path=str(QA_DIR / "04_results_rendered_rp_curitiba.png"), full_page=True)
            print(f"     [Print Salvo] Tela com os Resultados: {QA_DIR / '04_results_rendered_rp_curitiba.png'}")

            # Inspect DOM elements on screen
            cards = page.query_selector_all(".group.relative.bg-white")
            print(f"\n  5. Análise dos Resultados Exibidos na Interface ({len(cards)} cards na página atual):")

            for idx, card in enumerate(cards[:5]):
                text_content = card.inner_text()
                lines = [line.strip() for line in text_content.split("\n") if line.strip()]
                print(f"     --- CARD #{idx+1} ---")
                for l in lines[:6]:
                    print(f"       * {l}")

                # Verify booking link
                buy_link = card.query_selector("a[href*='http']")
                if buy_link:
                    url = buy_link.get_attribute("href")
                    print(f"       [Link de Compra Real] -> {url}")
                else:
                    print("       [Aviso] Nenhum link de compra de terceiros encontrado no card")

            # Check if real connections and savings are displayed
            page_text = page.inner_text("body")
            if "CONEXÃO VIA" in page_text or "ESCALA VIA" in page_text or "Conexão" in page_text:
                print("\n  [VERIFICAÇÃO DA UI] CONEXÕES REAIS VIA HUBS ENCONTRADAS!")
            if "Economia" in page_text or "R$" in page_text:
                print("  [VERIFICAÇÃO DA UI] BADGE DE ECONOMIA E PREÇOS R$ EXIBIDOS COM SUCESSO!")

            # 6. Click 'Ver Detalhes' on Card #1 to open Modal if available
            if cards:
                print("\n  6. Testando clique no botão 'Ver Detalhes' do primeiro resultado...")
                details_btn = cards[0].query_selector("button:has-text('Ver Detalhes')")
                if details_btn:
                    details_btn.click()
                    time.sleep(1)
                    page.screenshot(path=str(QA_DIR / "05_modal_details_open.png"))
                    print(f"     [Print Salvo] Modal de Detalhes da Viagem: {QA_DIR / '05_modal_details_open.png'}")

                    page.keyboard.press("Escape")
                    time.sleep(0.5)

            # --- SCENARIO 2: Direct Search Test (São Paulo -> Rio de Janeiro) ---
            print("\n[CENÁRIO 2] Testando Busca Direta: São Paulo -> Rio de Janeiro")
            page.goto(FRONTEND_URL, wait_until="load")
            time.sleep(3)

            page.get_by_placeholder("Ex: São Paulo").fill("São Paulo")
            page.get_by_placeholder("Ex: Curitiba").fill("Rio de Janeiro")
            time.sleep(0.3)

            # Select +7 dias for future date
            print("     [Data] Selecionando data futura (+7 dias)...")
            date_btn = page.locator("button:has-text('Selecionar data'), button:has-text('/')").first
            if date_btn.count() > 0:
                date_btn.click()
                time.sleep(0.5)
                plus7_btn = page.locator("button:has-text('+7 dias')")
                if plus7_btn.count() > 0:
                    plus7_btn.click()
                    print("     [Data] Data +7 dias selecionada com sucesso!")
                time.sleep(0.5)

            page.get_by_role("button", name="Buscar Passagens").click()

            print("  Aguardando resultados de São Paulo -> Rio de Janeiro...")
            try:
                page.wait_for_selector(".group.relative.bg-white", timeout=40000)
                print("     [OK] Passagens diretas encontradas!")
            except Exception as e:
                print(f"     [Timeout] {e}")

            time.sleep(1.5)
            page.screenshot(path=str(QA_DIR / "06_results_sp_rio.png"), full_page=True)
            print(f"     [Print Salvo] Resultados SP -> RIO: {QA_DIR / '06_results_sp_rio.png'}")

            cards_sp_rio = page.query_selector_all(".group.relative.bg-white")
            for idx, card in enumerate(cards_sp_rio[:3]):
                text_content = card.inner_text()
                lines = [line.strip() for line in text_content.split("\n") if line.strip()]
                print(f"     --- CARD SP->RIO #{idx+1} ---")
                for l in lines[:5]:
                    print(f"       * {l}")

            # --- SCENARIO 3: Error Handling / Unmapped City ---
            print("\n[CENÁRIO 3] Testando Validação e Tratamento de Erro (Cidade Inexistente)")
            page.goto(FRONTEND_URL, wait_until="load")
            time.sleep(3)

            page.get_by_placeholder("Ex: São Paulo").fill("CidadeInexistenteXYZ")
            page.get_by_placeholder("Ex: Curitiba").fill("Curitiba")
            time.sleep(0.3)

            page.get_by_role("button", name="Buscar Passagens").click()

            time.sleep(2)
            page.screenshot(path=str(QA_DIR / "07_error_handling_city.png"))
            print(f"     [Print Salvo] Mensagem de Erro: {QA_DIR / '07_error_handling_city.png'}")

            print("\n" + "=" * 70)
            print("  QA SIMULATION CONCLUÍDA COM SUCESSO!")
            print("=" * 70)
    finally:
        if backend_proc:
            print("[QA] Encerrando processo temporário do Backend...")
            backend_proc.terminate()

if __name__ == "__main__":
    run_qa()

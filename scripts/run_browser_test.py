"""
Live browser inspection for FindBus.
Fills origin, destination, date, submits search, and captures screenshots & results.
"""
import sys
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

FRONTEND_URL = "http://localhost:3000"
SCREENSHOTS_DIR = Path(__file__).parent.parent / "screenshots"
SCREENSHOTS_DIR.mkdir(exist_ok=True)

def run():
    print("[1] Launching Playwright browser...")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1280, 'height': 900})

        # Listen to console & network
        page.on("console", lambda msg: print(f"  [Browser Console] {msg.type.upper()}: {msg.text}"))

        def handle_response(response):
            if "api/search" in response.url:
                print(f"  [API Response] {response.status} {response.url}")
                try:
                    json_data = response.json()
                    print(f"  [API Data Total] {json_data.get('total')} routes")
                    routes = json_data.get('routes', [])
                    for i, r in enumerate(routes[:5]):
                        if r.get('type') == 'direct':
                            print(f"    - Route {i+1} (DIRECT): {r.get('origin')} -> {r.get('destination')} | R$ {r.get('price_brl')} | {r.get('bus_company')} ({r.get('source')})")
                        else:
                            conn = r.get('connection', {})
                            print(f"    - Route {i+1} (CONNECTION via {conn.get('hub_city')}): R$ {r.get('price_brl')} (Saved R$ {r.get('savings_brl')})")
                            for leg in r.get('legs', []):
                                print(f"        * Leg: {leg.get('origin')} -> {leg.get('destination')} | R$ {leg.get('price_brl')} | {leg.get('bus_company')} ({leg.get('source')})")
                except Exception as e:
                    print(f"  [API JSON Error] {e}")

        page.on("response", handle_response)

        print(f"  Navigating to {FRONTEND_URL}...")
        page.goto(FRONTEND_URL, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2000)

        # Take screenshot of home page
        screenshot_path1 = SCREENSHOTS_DIR / "live_01_home.png"
        page.screenshot(path=str(screenshot_path1))
        print(f"  Saved screenshot: {screenshot_path1.name}")

        # Fill search form: Ribeirao Preto -> Curitiba, 2026-09-29
        print("  Filling search inputs: Ribeirao Preto -> Curitiba (2026-09-29)...")
        page.evaluate("""
            () => {
                const inputs = document.querySelectorAll('input');
                const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                if (inputs[0]) {
                    setter.call(inputs[0], 'Ribeirao Preto');
                    inputs[0].dispatchEvent(new Event('input', {bubbles: true}));
                    inputs[0].dispatchEvent(new Event('change', {bubbles: true}));
                }
                if (inputs[1]) {
                    setter.call(inputs[1], 'Curitiba');
                    inputs[1].dispatchEvent(new Event('input', {bubbles: true}));
                    inputs[1].dispatchEvent(new Event('change', {bubbles: true}));
                }
                if (inputs[2]) {
                    setter.call(inputs[2], '2026-09-29');
                    inputs[2].dispatchEvent(new Event('input', {bubbles: true}));
                    inputs[2].dispatchEvent(new Event('change', {bubbles: true}));
                }
            }
        """)

        page.wait_for_timeout(1000)
        screenshot_path2 = SCREENSHOTS_DIR / "live_02_form_filled.png"
        page.screenshot(path=str(screenshot_path2))

        # Click search
        print("  Clicking Search button...")
        page.evaluate("""
            () => {
                const buttons = document.querySelectorAll('button');
                for (const btn of buttons) {
                    if (btn.textContent.includes('Buscar') || btn.textContent.includes('Search')) {
                        btn.click();
                        return true;
                    }
                }
                return false;
            }
        """)

        # Wait for API response and results rendering
        print("  Waiting for search to complete...")
        time.sleep(15)

        screenshot_path3 = SCREENSHOTS_DIR / "live_03_results.png"
        page.screenshot(path=str(screenshot_path3), full_page=True)
        print(f"  Saved screenshot: {screenshot_path3.name}")

        browser.close()
    print("[Done] Live browser test finished.")

if __name__ == "__main__":
    run()

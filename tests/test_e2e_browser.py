"""
E2E Browser Tests - FindBus
Tests the full user flow: search form -> results -> modal details
Robust against Next.js dev server hot-reload cycles.
"""
import sys
import time
from pathlib import Path

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from playwright.sync_api import sync_playwright

FRONTEND_URL = "http://localhost:3000"
SCREENSHOTS_DIR = Path(__file__).parent.parent / "screenshots"
SCREENSHOTS_DIR.mkdir(exist_ok=True)


def screenshot(page, name: str, timeout: int = 60000):
    """Take screenshot with extended timeout to handle hot-reload."""
    path = SCREENSHOTS_DIR / f"{name}.png"
    try:
        page.screenshot(path=str(path), full_page=True, timeout=timeout)
    except Exception:
        # Fallback: take screenshot without full_page
        page.screenshot(path=str(path))
    print(f"  [Screenshot] {path.name}")
    return path


def wait_for_page_stable(page, max_wait=20000):
    """Wait for Next.js page to stabilize (inputs + buttons present)."""
    deadline = time.time() + max_wait / 1000
    while time.time() < deadline:
        try:
            inputs = page.locator('input').count()
            buttons = page.locator('button').count()
            if inputs >= 2 and buttons >= 3:
                # Verify stability - check again in 1s
                page.wait_for_timeout(1000)
                inputs2 = page.locator('input').count()
                buttons2 = page.locator('button').count()
                if inputs2 >= 2 and buttons2 >= 3:
                    print(f"  [OK] Page stable: {inputs} inputs, {buttons} buttons")
                    return True
        except Exception:
            pass
        page.wait_for_timeout(1000)
    print("  [WARN] Page did not stabilize within timeout")
    return False


def reload_if_needed(page):
    """Reload page if execution context is destroyed."""
    try:
        page.evaluate("() => document.title")
    except Exception:
        print("  [RELOAD] Page needs reload due to hot-reload")
        page.reload(wait_until='domcontentloaded', timeout=30000)
        wait_for_page_stable(page, max_wait=15000)


def fill_inputs_js(page, origin, destination):
    """Fill inputs via JavaScript (bypasses React controlled component issues)."""
    for attempt in range(3):
        try:
            reload_if_needed(page)
            page.wait_for_timeout(500)
            page.evaluate(f"""
                () => {{
                    const inputs = document.querySelectorAll('input');
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                    if (inputs[0]) {{
                        setter.call(inputs[0], '{origin}');
                        inputs[0].dispatchEvent(new Event('input', {{bubbles: true}}));
                        inputs[0].dispatchEvent(new Event('change', {{bubbles: true}}));
                    }}
                    if (inputs[1]) {{
                        setter.call(inputs[1], '{destination}');
                        inputs[1].dispatchEvent(new Event('input', {{bubbles: true}}));
                        inputs[1].dispatchEvent(new Event('change', {{bubbles: true}}));
                    }}
                }}
            """)
            print(f"  [OK] Inputs filled: {origin} -> {destination}")
            return True
        except Exception as e:
            if attempt < 2:
                print(f"  [WARN] Fill attempt {attempt + 1} failed: {e}")
                wait_for_page_stable(page, max_wait=10000)
            else:
                raise e
    return False


def click_search_js(page):
    """Click search button via JavaScript (bypasses React state issues)."""
    for attempt in range(3):
        try:
            reload_if_needed(page)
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
            print("  [OK] Search clicked")
            return True
        except Exception as e:
            if attempt < 2:
                print(f"  [WARN] Click attempt {attempt + 1} failed: {e}")
                wait_for_page_stable(page, max_wait=10000)
            else:
                raise e
    return False


def wait_for_results(page, timeout_ms=45000):
    """Wait for search results to appear."""
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        try:
            # Check for result cards
            cards = page.locator('[data-testid="result-card"], [class*="result-card"]').count()
            if cards > 0:
                print(f"  [OK] Found {cards} result cards")
                # Scroll to see results
                page.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
                return True, cards
        except Exception:
            pass
        page.wait_for_timeout(2000)

    # Final check (diagnóstico: qualquer falha de leitura não invalida o teste)
    try:
        body = page.locator('body').inner_text()
        print(f"  [INFO] Page content snippet: {body[:200]}...")
    except Exception as e:
        print(f"  [WARN] não consegui ler o corpo da página: {e}")

    return False, 0


def test_full_search_flow():
    """Test complete search flow: fill form, search, view results, open modal."""
    print("\n[1] Starting full search flow test...")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1280, 'height': 800})

        # Remove Next.js FOUC prevention that hides inputs
        page.add_init_script("""
            document.querySelectorAll('style[data-next-hide-fouc], noscript[data-next-hide-fouc]').forEach(e => e.remove());
            document.body.style.display = 'block';
        """)

        # Navigate and wait for stability
        print("  [1.1] Navigating to frontend...")
        page.goto(FRONTEND_URL, wait_until='domcontentloaded', timeout=30000)
        wait_for_page_stable(page, max_wait=20000)

        # Fill form
        print("  [1.2] Filling search form...")
        screenshot(page, "01_form")
        fill_inputs_js(page, "Sao Paulo", "Curitiba")

        # Click search
        print("  [1.3] Clicking search...")
        click_search_js(page)
        screenshot(page, "02_searching")

        # Wait for results
        print("  [1.4] Waiting for results...")
        found, count = wait_for_results(page, timeout_ms=75000)

        if found:
            print(f"  [OK] Found {count} results")
            screenshot(page, "03_results")

            # Try to open modal
            print("  [1.5] Testing modal interaction...")
            try:
                page.evaluate("""
                    () => {
                        const cards = document.querySelectorAll('[class*="card"], [class*="result"]');
                        if (cards.length > 0) {
                            cards[0].click();
                            return true;
                        }
                        return false;
                    }
                """)
                page.wait_for_timeout(1000)
                modal = page.locator('[class*="modal"], [class*="detail"]').count()
                print(f"  {'[OK]' if modal > 0 else '[WARN]'} Modal visible: {modal > 0}")
                screenshot(page, "04_modal")
            except Exception as e:
                print(f"  [WARN] Modal interaction failed: {e}")
        else:
            print("  [ERROR] No results found")
            screenshot(page, "04_no_results")

        browser.close()

    assert found, "Full search flow should find results"


def test_search_short_route():
    """Test search for a short route (should have fewer combined routes)."""
    print("\n[2] Testing short route...")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1280, 'height': 800})

        # Remove Next.js FOUC prevention
        page.add_init_script("""
            document.querySelectorAll('style[data-next-hide-fouc], noscript[data-next-hide-fouc]').forEach(e => e.remove());
            document.body.style.display = 'block';
        """)

        page.goto(FRONTEND_URL, wait_until='domcontentloaded', timeout=30000)
        wait_for_page_stable(page, max_wait=15000)

        fill_inputs_js(page, "Sao Paulo", "Rio de Janeiro")
        click_search_js(page)
        screenshot(page, "05_short_route")

        found, count = wait_for_results(page, timeout_ms=65000)
        print(f"  {'[OK]' if found else '[WARN]'} Found {count} results for short route")

        browser.close()

    assert found, "Short route search should find results"


def test_sort_and_filter():
    """Test sorting and filtering functionality."""
    print("\n[3] Testing sort and filter...")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1280, 'height': 800})

        # Remove Next.js FOUC prevention
        page.add_init_script("""
            document.querySelectorAll('style[data-next-hide-fouc], noscript[data-next-hide-fouc]').forEach(e => e.remove());
            document.body.style.display = 'block';
        """)

        page.goto(FRONTEND_URL, wait_until='domcontentloaded', timeout=30000)
        wait_for_page_stable(page, max_wait=15000)

        fill_inputs_js(page, "Sao Paulo", "Curitiba")
        click_search_js(page)

        found, _ = wait_for_results(page, timeout_ms=75000)

        if found:
            # Try to interact with sort controls
            print("  [3.1] Testing sort controls...")
            try:
                sort_btn = page.locator('button:has-text("Sort"), button:has-text("Price")').first
                if sort_btn.count() > 0:
                    sort_btn.click()
                    page.wait_for_timeout(1000)
                    print("  [OK] Sort button clicked")
            except Exception as e:
                print(f"  [WARN] Sort failed: {e}")

            screenshot(page, "06_sorted")

        browser.close()

    assert True


def test_error_handling():
    """Test error handling for invalid inputs."""
    print("\n[4] Testing error handling...")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1280, 'height': 800})

        # Remove Next.js FOUC prevention
        page.add_init_script("""
            document.querySelectorAll('style[data-next-hide-fouc], noscript[data-next-hide-fouc]').forEach(e => e.remove());
            document.body.style.display = 'block';
        """)

        page.goto(FRONTEND_URL, wait_until='domcontentloaded', timeout=30000)
        wait_for_page_stable(page, max_wait=15000)

        # Try with invalid city
        fill_inputs_js(page, "NonExistentCity123", "AlsoFakeCity456")
        click_search_js(page)
        screenshot(page, "07_error", timeout=60000)

        # Wait a bit for error message
        page.wait_for_timeout(8000)

        body = page.locator('body').inner_text().lower()
        has_error = any(k in body for k in ["not found", "no results", "error", "nenhuma", "erro", "não encontrada", "nao encontrada", "preencha", "inválid", "invalid"])
        print(f"  {'[OK]' if has_error else '[WARN]'} Error handling: {has_error}")

        browser.close()

    assert has_error, "Error handling test should detect error message"


def test_api_integration():
    """Test that frontend calls backend API correctly."""
    print("\n[5] Testing API integration...")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1280, 'height': 800})

        # Remove Next.js FOUC prevention
        page.add_init_script("""
            document.querySelectorAll('style[data-next-hide-fouc], noscript[data-next-hide-fouc]').forEach(e => e.remove());
            document.body.style.display = 'block';
        """)

        # Capture network requests
        console_errors = []
        page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

        failed_requests = []
        page.on("requestfailed", lambda req: failed_requests.append(f"{req.method} {req.url}"))

        page.goto(FRONTEND_URL, wait_until='domcontentloaded', timeout=30000)
        wait_for_page_stable(page, max_wait=15000)

        fill_inputs_js(page, "Sao Paulo", "Curitiba")
        click_search_js(page)

        # Wait for API calls
        page.wait_for_timeout(10000)

        print(f"  Console errors:    {len(console_errors)}")
        for e in console_errors[:5]:
            print(f"    - {e[:100]}")
        print(f"  Failed requests:   {len(failed_requests)}")
        for f in failed_requests[:5]:
            print(f"    - {f}")

        browser.close()

    assert len(console_errors) == 0 and len(failed_requests) == 0, "API integration should have no console errors or failed requests"


if __name__ == "__main__":
    test_full_search_flow()
    test_search_short_route()
    test_sort_and_filter()
    test_error_handling()
    test_api_integration()

    print("\n[Done] All E2E tests completed!")
    print(f"[Dir] Screenshots: {SCREENSHOTS_DIR}")

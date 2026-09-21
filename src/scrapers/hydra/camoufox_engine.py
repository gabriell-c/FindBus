"""
Camoufox Engine - Anti-detection browser initialization
Uses Playwright's existing Chromium — no separate binary download
"""
import asyncio
import logging
from pathlib import Path
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)

CAMOUFOX_PROFILE_DIR = Path(__file__).resolve().parent.parent.parent.parent / "camoufox_browser"


class CamoufoxEngine:
    """Camoufox stealth browser for anti-detection scraping."""

    def __init__(self, headless: bool = True, profile_dir: Optional[Path] = None):
        self.headless = headless
        self.profile_dir = profile_dir or CAMOUFOX_PROFILE_DIR
        self._browser = None
        self._context = None
        self._page = None
        self._cdp_url: Optional[str] = None

    async def start(self) -> None:
        """Start Camoufox browser and get CDP URL."""
        try:
            from camoufox.async_api import AsyncCamoufox

            # Create browser with stealth settings
            self._browser = AsyncCamoufox(
                headless=self.headless,
                profile_dir=str(self.profile_dir),
            )

            # Get CDP endpoint for Scrapling
            self._cdp_url = self._browser.cdp_url

            logger.info(f"Camoufox started at {self._cdp_url}")

        except ImportError:
            logger.error("Camoufox not installed. Run: pip install camoufox")
            raise
        except Exception as e:
            logger.error(f"Failed to start Camoufox: {e}")
            raise

    async def stop(self) -> None:
        """Stop Camoufox browser."""
        if self._browser:
            try:
                await self._browser.close()
                logger.info("Camoufox stopped")
            except Exception as e:
                logger.warning(f"Error stopping Camoufox: {e}")
            finally:
                self._browser = None
                self._cdp_url = None

    @property
    def cdp_url(self) -> Optional[str]:
        """Get CDP URL for Scrapling."""
        return self._cdp_url

    async def screenshot(self, path: str) -> None:
        """Take screenshot of current page."""
        if self._page:
            try:
                await self._page.screenshot(path=path, full_page=True)
                logger.info(f"Screenshot saved to {path}")
            except Exception as e:
                logger.warning(f"Screenshot failed: {e}")

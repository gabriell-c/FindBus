"""
Camoufox Engine - Anti-detection browser using Playwright's Firefox
Camoufox is a Playwright-based Firefox wrapper for anti-detection scraping.
"""
import asyncio
import logging
from pathlib import Path
from typing import Optional, Any

logger = logging.getLogger(__name__)

CAMOUFOX_PROFILE_DIR = Path(__file__).resolve().parent.parent.parent.parent / "camoufox_browser"


class CamoufoxEngine:
    """Camoufox stealth browser wrapper around Playwright Firefox."""

    def __init__(self, headless: bool = True, profile_dir: Optional[Path] = None):
        self.headless = headless
        self.profile_dir = profile_dir or CAMOUFOX_PROFILE_DIR
        self._browser = None
        self._page = None

    async def start(self) -> Any:
        """Start Camoufox/Playwright browser and return the Browser object."""
        try:
            from camoufox import AsyncCamoufox

            browser = AsyncCamoufox(headless=self.headless)
            self._browser = await browser.start()

            logger.info("Camoufox/Playwright Firefox started")
            return self._browser

        except ImportError:
            logger.error("Camoufox not installed. Run: pip install camoufox")
            raise
        except Exception as e:
            logger.error(f"Failed to start Camoufox: {e}")
            raise

    async def stop(self) -> None:
        """Stop Camoufox/Playwright browser."""
        if self._browser:
            try:
                await self._browser.close()
                logger.info("Camoufox stopped")
            except Exception as e:
                logger.warning(f"Error stopping Camoufox: {e}")
            finally:
                self._browser = None
                self._page = None

    async def close(self) -> None:
        """Alias for stop()."""
        await self.stop()

    async def new_page(self, **kwargs) -> Any:
        """Create a new page in the browser."""
        if not self._browser:
            await self.start()
        self._page = await self._browser.new_page(**kwargs)
        return self._page

    async def get_page(self) -> Any:
        """Get or create the current page."""
        if not self._page:
            return await self.new_page()
        return self._page

    @property
    def is_running(self) -> bool:
        """Check if browser is running."""
        return self._browser is not None

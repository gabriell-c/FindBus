"""
Scrapling Driver - Human-like browser automation via CDP
Uses Scrapling's StealthyFetcher with Camoufox CDP URL
"""
import asyncio
import logging
from typing import Optional, Dict, Any, List
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class ScraplingResult:
    """Result from Scrapling fetch."""
    success: bool
    html: str = ""
    error: str = ""
    status_code: int = 0
    headers: Dict[str, str] = field(default_factory=dict)


class ScraplingDriver:
    """
    Human-like driver using Scrapling's StealthyFetcher.
    Uses Camoufox CDP URL for anti-detection.
    """

    def __init__(self, cdp_url: str, max_retries: int = 3):
        self.cdp_url = cdp_url
        self.max_retries = max_retries
        self._fetcher = None

    async def start(self) -> None:
        """Initialize StealthyFetcher."""
        try:
            from scrapling.fetchers import StealthyFetcher
            self._fetcher = StealthyFetcher(
                cdps=self.cdp_url,
                hide_canvas=True,
                block_webrtc=True,
                stealth=True,
            )
            logger.info("ScraplingDriver initialized with Camoufox CDP")
        except ImportError:
            logger.error("Scrapling not installed. Run: pip install scrapling")
            raise

    async def fetch(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        wait_for: Optional[str] = None,
        timeout: int = 30,
    ) -> ScraplingResult:
        """
        Fetch URL with anti-detection.

        Args:
            url: Target URL
            headers: Custom headers
            wait_for: CSS selector to wait for
            timeout: Request timeout in seconds
        """
        if not self._fetcher:
            return ScraplingResult(
                success=False,
                error="Fetcher not initialized. Call start() first."
            )

        for attempt in range(self.max_retries):
            try:
                response = await self._fetcher.fetch(
                    url=url,
                    headers=headers,
                    wait_for=wait_for,
                    timeout=timeout,
                )

                result = ScraplingResult(
                    success=True,
                    html=response.html if hasattr(response, 'html') else str(response),
                    status_code=response.status if hasattr(response, 'status') else 200,
                    headers=dict(response.headers) if hasattr(response, 'headers') else {},
                )

                return result

            except Exception as e:
                logger.warning(f"Fetch attempt {attempt + 1} failed for {url}: {e}")
                if attempt < self.max_retries - 1:
                    await asyncio.sleep(2 ** attempt)

        return ScraplingResult(
            success=False,
            error=f"Failed after {self.max_retries} attempts: {e}"
        )

    async def stop(self) -> None:
        """Cleanup resources."""
        if self._fetcher:
            try:
                await self._fetcher.close()
            except Exception as e:
                logger.warning(f"Error stopping ScraplingDriver: {e}")
            finally:
                self._fetcher = None

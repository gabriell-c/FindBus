"""
Scrapling Driver - Anti-detection web fetching with Scrapling
Uses Scrapling's StealthyFetcher with built-in stealth mode.
"""
import asyncio
import logging
from dataclasses import dataclass
from typing import Optional, Any

logger = logging.getLogger(__name__)


@dataclass
class ScraplingResult:
    """Result from Scrapling fetch."""
    url: str
    html: str
    status_code: int
    headers: dict
    success: bool
    error: Optional[str] = None


class ScraplingDriver:
    """Driver for Scrapling's StealthyFetcher."""

    def __init__(self):
        self._fetcher = None

    async def initialize(self) -> None:
        """Initialize Scrapling fetcher."""
        try:
            from scrapling import StealthyFetcher
            self._fetcher = StealthyFetcher()
            logger.info("Scrapling driver initialized")
        except ImportError:
            logger.error("Scrapling not installed. Run: pip install scrapling")
            raise

    async def fetch(
        self,
        url: str,
        headers: Optional[dict] = None,
        timeout: int = 30,
        **kwargs
    ) -> ScraplingResult:
        """Fetch a page using Scrapling's stealth fetcher."""
        try:
            # Configura o fetcher uma vez
            from scrapling import StealthyFetcher
            if not self._fetcher:
                self._fetcher = StealthyFetcher()

            # Usa async_fetch (assíncrono nativo)
            response = await self._fetcher.async_fetch(
                url,
                headers=headers or self._default_headers(),
                **kwargs
            )

            # Scrapling Response object
            html = getattr(response, 'text', '') or ''
            status = getattr(response, 'status', 0)
            resp_headers = getattr(response, 'headers', {})
            if resp_headers and not isinstance(resp_headers, dict):
                resp_headers = dict(resp_headers)

            return ScraplingResult(
                url=getattr(response, 'url', url),
                html=html,
                status_code=status,
                headers=resp_headers or {},
                success=bool(html) and status == 200,
            )
        except Exception as e:
            logger.warning(f"Scrapling fetch error: {e}")
            return ScraplingResult(
                url=url, html="", status_code=0,
                headers={}, success=False,
                error=str(e)
            )

    def _default_headers(self) -> dict:
        """Return default stealth headers."""
        return {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip, deflate, br",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
        }

    async def close(self) -> None:
        """Cleanup resources."""
        self._fetcher = None

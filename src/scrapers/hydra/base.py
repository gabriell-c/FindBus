"""
Hydra Base Scraper - Combined Camoufox + Scrapling + Crawl4AI architecture
Single browser process with multiple heads for anti-detection scraping.
"""
import asyncio
import logging
from abc import ABC, abstractmethod
from typing import Any

from src.scrapers.hydra.camoufox_engine import CamoufoxEngine
from src.scrapers.hydra.scrapling_driver import ScraplingDriver, ScraplingResult
from src.scrapers.hydra.crawl4ai_extractor import Crawl4AIExtractor, ExtractorSchema

logger = logging.getLogger(__name__)


class HydraBaseScraper(ABC):
    """Base class for Hydra-architectured scrapers."""

    def __init__(self, name: str, headless: bool = True):
        self.name = name
        self.headless = headless
        self._camoufox: CamoufoxEngine | None = None
        self._scrapling: ScraplingDriver | None = None
        self._extractor: Crawl4AIExtractor | None = None

    async def initialize(self) -> None:
        """Initialize all Hydra components."""
        self._camoufox = CamoufoxEngine(headless=self.headless)
        self._scrapling = ScraplingDriver()
        self._extractor = Crawl4AIExtractor()

        await self._camoufox.start()
        await self._scrapling.initialize()
        await self._extractor.initialize()

        self._register_schemas()
        logger.info(f"{self.name} Hydra initialized")

    def _register_schemas(self) -> None:  # noqa: B027 - hook de template no-op de propósito
        """Register CSS extraction schemas. Override in subclasses.

        Intentionally a no-op hook in the base class (default has no schemas);
        only concrete scrapers register real schemas.
        """

    def register_schema(self, name: str, schema: ExtractorSchema) -> None:
        """Register a CSS extraction schema."""
        if not hasattr(self, '_extractor') or not self._extractor:
            return
        self._extractor.register_schema(name, schema)

    async def fetch_page(
        self,
        url: str,
        timeout: int = 30,
        **kwargs
    ) -> str | None:
        """Fetch a page and return HTML content."""
        try:
            result: ScraplingResult = await self._scrapling.fetch(
                url, timeout=timeout, **kwargs
            )

            if result.success and result.html:
                return result.html

            logger.warning(f"{self.name}: Failed to fetch {url}")
            return None

        except Exception as e:
            logger.error(f"{self.name}: Fetch error: {e}")
            return None

    async def extract_data(
        self,
        html: str,
        schema_name: str,
        base_url: str | None = None
    ) -> list[dict[str, Any]]:
        """Extract data using registered schema."""
        if not html:
            return []

        try:
            return await self._extractor.extract(html, schema_name, base_url)
        except Exception as e:
            logger.warning(f"{self.name}: Extraction error: {e}")
            return []

    async def close(self) -> None:
        """Cleanup all Hydra components."""
        tasks = []
        if self._camoufox:
            tasks.append(self._camoufox.stop())
        if self._scrapling:
            tasks.append(self._scrapling.close())
        if self._extractor:
            tasks.append(self._extractor.close())

        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    @abstractmethod
    async def search(self, origin: str, destination: str, date_str: str) -> list[dict[str, Any]]:
        """Implement search logic in subclass."""
        pass

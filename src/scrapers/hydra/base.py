"""
HydraBaseScraper - Base class for hybrid scrapers
Combines Camoufox + Scrapling + Crawl4AI
"""
import asyncio
import logging
from abc import ABC, abstractmethod
from typing import Optional, List, Dict, Any
from pathlib import Path
from datetime import datetime

from .camoufox_engine import CamoufoxEngine
from .scrapling_driver import ScraplingDriver
from .crawl4ai_extractor import Crawl4AIExtractor, ExtractorSchema

logger = logging.getLogger(__name__)


class HydraBaseScraper(ABC):
    """
    Base scraper using Hydra architecture:
    - Camoufox for anti-detection
    - Scrapling for human-like browsing
    - Crawl4AI for semantic extraction
    """

    def __init__(self, name: str, headless: bool = True):
        self.name = name
        self.headless = headless
        self.engine: Optional[CamoufoxEngine] = None
        self.driver: Optional[ScraplingDriver] = None
        self.extractor: Optional[Crawl4AIExtractor] = None
        self._initialized = False

    async def initialize(self) -> None:
        """Initialize all Hydra components."""
        if self._initialized:
            return

        logger.info(f"Initializing {self.name} Hydra scraper")

        # Start Camoufox
        self.engine = CamoufoxEngine(headless=self.headless)
        await self.engine.start()

        # Start Scrapling with CDP
        if self.engine.cdp_url:
            self.driver = ScraplingDriver(cdp_url=self.engine.cdp_url)
            await self.driver.start()

        # Start Crawl4AI extractor
        self.extractor = Crawl4AIExtractor()
        await self.extractor.start()

        # Register schemas
        self._register_schemas()

        self._initialized = True
        logger.info(f"{self.name} Hydra scraper initialized")

    def _register_schemas(self) -> None:
        """Register CSS extraction schemas. Override in subclasses."""
        pass

    async def fetch_page(
        self,
        url: str,
        wait_for: Optional[str] = None,
        timeout: int = 30,
    ) -> Optional[str]:
        """Fetch a page and return HTML."""
        if not self.driver:
            await self.initialize()

        result = await self.driver.fetch(
            url=url,
            wait_for=wait_for,
            timeout=timeout,
        )

        if result.success:
            return result.html
        else:
            logger.error(f"{self.name}: Failed to fetch {url}: {result.error}")
            return None

    async def extract_data(
        self,
        html: str,
        schema_name: str,
    ) -> List[Dict[str, Any]]:
        """Extract data from HTML using registered schema."""
        if not self.extractor:
            await self.initialize()

        return await self.extractor.extract(html, schema_name)

    async def quick_extract(
        self,
        html: str,
        selector: str,
        attributes: Optional[List[str]] = None,
        multiple: bool = True,
    ) -> List[Dict[str, Any]]:
        """Quick extraction without pre-registered schema."""
        if not self.extractor:
            await self.initialize()

        return await self.extractor.extract_from_raw(
            html=html,
            selector=selector,
            attributes=attributes,
            multiple=multiple,
        )

    async def close(self) -> None:
        """Cleanup all resources."""
        if self.driver:
            await self.driver.stop()
        if self.extractor:
            await self.extractor.stop()
        if self.engine:
            await self.engine.stop()
        self._initialized = False
        logger.info(f"{self.name} Hydra scraper closed")

    @abstractmethod
    async def search(
        self,
        origin: str,
        destination: str,
        date: str,
    ) -> List[Dict[str, Any]]:
        """Search for trips. Must be implemented by subclasses."""
        pass

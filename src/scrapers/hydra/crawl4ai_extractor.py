"""
Crawl4AI Extractor - CSS schema extraction using JsonCssExtractionStrategy
Uses raw://html protocol for fast extraction without second browser
"""
import logging
from typing import Dict, Any, List, Optional
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class ExtractorSchema:
    """CSS extraction schema for Crawl4AI."""
    name: str
    css_selector: str
    attributes: List[str] = field(default_factory=list)
    children: Optional['ExtractorSchema'] = None
    multiple: bool = False


class Crawl4AIExtractor:
    """
    Semantic web extraction using Crawl4AI JsonCssExtractionStrategy.
    Uses raw://html protocol — no second browser needed.
    """

    def __init__(self):
        self._crawler = None
        self._schemas: Dict[str, ExtractorSchema] = {}

    async def start(self) -> None:
        """Initialize Crawl4AI crawler."""
        try:
            from crawl4ai import AsyncWebCrawler
            self._crawler = AsyncWebCrawler()
            await self._crawler.start()
            logger.info("Crawl4AIExtractor initialized")
        except ImportError:
            logger.error("Crawl4AI not installed. Run: pip install crawl4ai")
            raise

    async def stop(self) -> None:
        """Cleanup resources."""
        if self._crawler:
            try:
                await self._crawler.close()
            except Exception as e:
                logger.warning(f"Error stopping Crawl4AIExtractor: {e}")
            finally:
                self._crawler = None

    def register_schema(self, name: str, schema: ExtractorSchema) -> None:
        """Register a CSS extraction schema."""
        self._schemas[name] = schema
        logger.info(f"Registered schema: {name}")

    async def extract(
        self,
        html: str,
        schema_name: str,
    ) -> List[Dict[str, Any]]:
        """
        Extract data from HTML using registered schema.

        Args:
            html: Raw HTML content
            schema_name: Name of registered schema
        """
        if schema_name not in self._schemas:
            raise ValueError(f"Schema '{schema_name}' not registered")

        schema = self._schemas[schema_name]

        try:
            from crawl4ai import JsonCssExtractionStrategy

            # Build extraction config
            config = {
                "name": schema.name,
                "selector": schema.css_selector,
                "multiple": schema.multiple,
            }

            if schema.attributes:
                config["attributes"] = schema.attributes

            # Use raw://html protocol
            url = f"raw://html"

            strategy = JsonCssExtractionStrategy(config)

            if self._crawler:
                result = await self._crawler.arun(
                    url=url,
                    html=html,
                    extraction_strategy=strategy,
                )

                if result.success and result.extracted_content:
                    import json
                    return json.loads(result.extracted_content)

            return []

        except Exception as e:
            logger.error(f"Extraction failed for schema '{schema_name}': {e}")
            return []

    async def extract_from_raw(
        self,
        html: str,
        selector: str,
        attributes: Optional[List[str]] = None,
        multiple: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Quick extraction without pre-registered schema.

        Args:
            html: Raw HTML content
            selector: CSS selector
            attributes: Attributes to extract
            multiple: Whether to extract multiple elements
        """
        try:
            from crawl4ai import JsonCssExtractionStrategy

            config = {
                "selector": selector,
                "multiple": multiple,
            }

            if attributes:
                config["attributes"] = attributes

            strategy = JsonCssExtractionStrategy(config)
            url = "raw://html"

            if self._crawler:
                result = await self._crawler.arun(
                    url=url,
                    html=html,
                    extraction_strategy=strategy,
                )

                if result.success and result.extracted_content:
                    import json
                    return json.loads(result.extracted_content)

            return []

        except Exception as e:
            logger.error(f"Quick extraction failed: {e}")
            return []

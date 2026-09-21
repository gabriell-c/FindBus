"""
Crawl4AI Extractor - Semantic web extraction with CSS schemas
Uses Crawl4AI's JsonCssExtractionStrategy for structured data extraction.
"""
import asyncio
import logging
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional

logger = logging.getLogger(__name__)


@dataclass
class ExtractorSchema:
    """Schema for CSS-based data extraction."""
    name: str
    css_selector: str
    attributes: List[str] = field(default_factory=list)
    multiple: bool = True


class Crawl4AIExtractor:
    """Extractor using Crawl4AI's semantic extraction."""

    def __init__(self):
        self._schemas: Dict[str, ExtractorSchema] = {}
        self._extractor = None

    def register_schema(self, name: str, schema: ExtractorSchema) -> None:
        """Register an extraction schema."""
        self._schemas[name] = schema
        logger.info(f"Registered schema: {name}")

    async def initialize(self) -> None:
        """Initialize Crawl4AI extractor."""
        try:
            from crawl4ai import AsyncWebCrawler
            self._extractor = AsyncWebCrawler()
            await self._extractor.__aenter__()
            logger.info("Crawl4AI extractor initialized")
        except ImportError:
            logger.warning("Crawl4AI not installed, extraction will use regex fallback")
            self._extractor = None

    async def extract(
        self,
        html: str,
        schema_name: str,
        base_url: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Extract data using registered schema."""
        schema = self._schemas.get(schema_name)
        if not schema:
            logger.warning(f"No schema registered for: {schema_name}")
            return []

        if not self._extractor:
            # Fallback to regex extraction
            return self._regex_extract(html, schema)

        try:
            # Use raw HTML with Crawl4AI
            from crawl4ai import JsonCssExtractionStrategy

            strategy = JsonCssExtractionStrategy(
                schema={
                    "name": schema.name,
                    "selector": schema.css_selector,
                    "multiple": schema.multiple,
                    "extract": {attr: f"@{attr}" for attr in schema.attributes} if schema.attributes else None,
                }
            )

            result = await asyncio.wait_for(
                asyncio.to_thread(
                    self._extractor.arun,
                    f"raw://{html[:1000]}",  # Crawl4AI accepts raw HTML via raw:// protocol
                    extraction_strategy=strategy,
                ),
                timeout=15
            )

            if result.success and result.extracted_content:
                import json
                return json.loads(result.extracted_content)

            return []

        except Exception as e:
            logger.warning(f"Crawl4AI extraction failed, using regex fallback: {e}")
            return self._regex_extract(html, schema)

    def _regex_extract(self, html: str, schema: ExtractorSchema) -> List[Dict[str, Any]]:
        """Fallback regex extraction."""
        import re
        results = []

        # Simple regex-based extraction
        pattern = re.compile(schema.css_selector.replace(".", r"\.").replace("#", r"\#"), re.IGNORECASE)
        matches = pattern.findall(html)

        for match in matches:
            item = {}
            for attr in schema.attributes:
                attr_pattern = re.compile(rf'{attr}=["\']([^"\']+)["\']', re.IGNORECASE)
                attr_match = attr_pattern.search(html)
                if attr_match:
                    item[attr] = attr_match.group(1)
            if item:
                results.append(item)

        return results[:20]  # Limit results

    async def close(self) -> None:
        """Cleanup resources."""
        if self._extractor:
            try:
                await self._extractor.__aexit__(None, None, None)
            except Exception:
                pass
            self._extractor = None

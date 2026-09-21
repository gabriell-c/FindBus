"""
Hydra Scraper Architecture
Camoufox + Scrapling via CDP + Crawl4AI CSS extraction
No LLM on hot path, no second browser
"""
from .camoufox_engine import CamoufoxEngine
from .scrapling_driver import ScraplingDriver, ScraplingResult
from .crawl4ai_extractor import Crawl4AIExtractor, ExtractorSchema
from .base import HydraBaseScraper

__all__ = ["CamoufoxEngine", "ScraplingDriver", "Crawl4AIExtractor", "HydraBaseScraper", "ExtractorSchema", "ScraplingResult"]

"""Update src/scrapers/__init__.py to export all scrapers."""
from src.scrapers.clickbus import ClickBusScraper
from src.scrapers.buser import BuserScraper
from src.scrapers.flixbus import FlixBusScraper
from src.scrapers.queropassagem import QueroPassagemScraper
from src.scrapers.deonibus import DeOnibusScraper
from src.scrapers.buson import BusonScraper
from src.scrapers.blablacar import BlaBlaCarScraper
from src.scrapers.busbud import BusBudScraper

__all__ = [
    "ClickBusScraper",
    "BuserScraper",
    "FlixBusScraper",
    "QueroPassagemScraper",
    "DeOnibusScraper",
    "BusonScraper",
    "BlaBlaCarScraper",
    "BusBudScraper",
]

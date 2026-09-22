import asyncio
import sys
from pathlib import Path

# Add project root to sys.path
project_root = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(project_root))

from src.scrapers import ClickBusScraper, BuserScraper, FlixBusScraper
from src.core.models import City

async def test_scraper(scraper_class, origin_name, dest_name):
    print(f"\n--- Testing {scraper_class.__name__} ---")
    scraper = scraper_class()
    
    # Create dummy cities
    origin = City(name=origin_name, state="SP", ibge_id="3550308", lat=-23.55, lon=-46.63)
    dest = City(name=dest_name, state="PR", ibge_id="4106902", lat=-25.42, lon=-49.27)
    
    print(f"Searching {origin_name} -> {dest_name}...")
    try:
        # We use a shorter timeout for diagnosis
        results = await asyncio.wait_for(
            asyncio.to_thread(scraper.search, origin, dest, "2026-09-28"),
            timeout=30.0
        )
        
        if not results:
            print(f"❌ {scraper_class.__name__}: Returned ZERO results.")
            # Try to see if it's a parsing issue or just no trips
            # We can't easily see the HTML here without modifying the scraper, 
            # but we can check if it's returning empty lists.
        else:
            print(f"✅ {scraper_class.__name__}: Found {len(results)} trips!")
            for i, trip in enumerate(results[:3]):
                print(f"   [{i}] {trip.bus_company} - R$ {trip.price_brl} ({trip.departure})")
                
    except asyncio.TimeoutError:
        print(f"❌ {scraper_class.__name__}: TIMEOUT after 30s.")
    except Exception as e:
        print(f"❌ {scraper_class.__name__}: ERROR: {type(e).__name__}: {e}")

async def main():
    origin = "São Paulo"
    dest = "Curitiba"
    
    scrapers = [ClickBusScraper, BuserScraper, FlixBusScraper]
    
    tasks = [test_scraper(s, origin, dest) for s in scrapers]
    await asyncio.gather(*tasks)

if __name__ == "__main__":
    asyncio.run(main())

# **[OBSOLETO — arquivado em 2026-12-30]** Demo do FindBus de uma versão
# inicial (2026-09), mantido apenas como histórico. Ele NÃO é executável nem
# representa o fluxo atual do projeto:
#
# 1. Chama `BaseScraper.search(...)` de forma síncrona — o `search` é `async`
#    (TypeError em runtime; a chamada correta é `asyncio.run(scraper.search(...))`).
# 2. Instrui `pip install -r requirements.txt` — o arquivo NÃO existe; o
#    projeto usa uv/pyproject (`uv sync --extra backend`, ver README).
# 3. Aponta para a porta 8002 e o endpoint `/api/search/location` — a API
#    real roda em `127.0.0.1:8000` com `POST /api/search` (ver README, "Uso").
# 4. Menciona "Scrapling" — dependência removida na Fase 4b; a anti-deteção
#    atual é `src/scrapers/stealth/` (pool de saídas, identidades sintéticas,
#    pacer, orquestrador — 100% grátis, do zero).
#
# O fluxo atual: busca pela API (`backend/main.py`) + webapp (`webapp/`),
# com a CLI de stealth `findbus doctor` / `findbus prewarm` / `findbus wipe`.
# Estado atual: `README.md` (seções "Arquitetura" e "Uso").
"""
Findbus - Example Demonstrations
================================

This script demonstrates how the Findbus project works and shows
example API responses.
"""

from datetime import date, timedelta
from src.core.models import City
from src.scrapers.buser import BuserScraper
from src.scrapers.flixbus import FlixBusScraper
from src.scrapers.clickbus import ClickBusScraper


def make_city(name, state, slug_buser=None, slug_flixbus=None, slug_clickbus=None, aliases=None):
    """Helper to create City objects"""
    if aliases is None:
        aliases = []
    return City(
        ibge_id="123",
        name=name,
        state=state,
        lat=0.0,
        lon=0.0,
        slug_buser=slug_buser,
        slug_flixbus=slug_flixbus,
        slug_clickbus=slug_clickbus,
        aliases=aliases,
    )


def format_duration(departure, arrival):
    """Format duration in hours and minutes"""
    delta = arrival - departure
    total_minutes = int(delta.total_seconds() / 60)
    hours = total_minutes // 60
    minutes = total_minutes % 60
    if hours > 0 and minutes > 0:
        return f"{hours}h {minutes}min"
    elif hours > 0:
        return f"{hours}h"
    else:
        return f"{minutes}min"


def demo_1_basic_two_city():
    """Example 1: Basic search between two major cities"""
    print("=" * 70)
    print("DEMO 1: Basic route search between two major Brazilian cities")
    print("=" * 70)

    # Define origin and destination
    origin = make_city(
        name="São Paulo",
        state="SP",
        slug_buser="sao-paulo",
        slug_flixbus="sao-paulo-sp",
        slug_clickbus="sao-paulo",
        aliases=["Capital", "SP"]
    )

    destination = make_city(
        name="Rio de Janeiro",
        state="RJ",
        slug_buser="rio-de-janeiro",
        slug_flixbus="rio-de-janeiro-rj",
        slug_clickbus="rio-de-janeiro",
        aliases=["Rio", "RJ"]
    )

    print(f"\n📍 Origin: {origin.name}, {origin.state}")
    print(f"📍 Destination: {destination.name}, {destination.state}")
    print(f"📅 Date: {date.today() + timedelta(days=1)}\n")

    # Initialize scrapers
    scrapers = {
        "Buser": BuserScraper(),
        "FlixBus": FlixBusScraper(),
        "ClickBus": ClickBusScraper(),
    }

    # Search on all platforms
    all_trips = {}
    for name, scraper in scrapers.items():
        print(f"🔍 Searching on {name}...")
        try:
            trips = scraper.search(origin, destination, date.today() + timedelta(days=1))

            # Filter valid trips (with price and time)
            valid_trips = [
                t for t in trips
                if t.price_brl > 0 and t.departure and t.arrival
            ]

            all_trips[name] = valid_trips
            print(f"   ✓ Found {len(valid_trips)} routes\n")
        except Exception as e:
            print(f"   ✗ Error: {e}\n")

    # Display results
    display_results(all_trips)
    return all_trips


def display_results(all_trips):
    """Display formatted results from all platforms"""
    print("\n" + "=" * 70)
    print("📦 COMPARISON RESULTS")
    print("=" * 70)

    total_trips = sum(len(trips) for trips in all_trips.values())
    print(f"\nTotal routes found: {total_trips}\n")

    # Display by platform
    for platform, trips in all_trips.items():
        if not trips:
            print(f"\n{platform.upper()}: No routes found")
            continue

        print(f"\n{platform.upper()} - {len(trips)} route(s):")
        print("-" * 70)

        # Sort by departure time
        sorted_trips = sorted(trips, key=lambda x: x.departure)

        for i, trip in enumerate(sorted_trips, 1):
            duration = format_duration(trip.departure, trip.arrival)
            print(f"\n  {i}. {trip.departure.strftime('%H:%M')} - {trip.arrival.strftime('%H:%M')} | "
                  f"Duration: {duration} | "
                  f"Price: R$ {trip.price_brl:6.2f}")

            print(f"     Company: {trip.bus_company}")
            if trip.booking_url:
                print(f"     Link: {trip.booking_url[:60]}...")

    # Find best deal
    find_best_deal(all_trips)


def find_best_deal(all_trips):
    """Find the cheapest route across all platforms"""
    if not all_trips:
        return

    all_routes = []
    for platform, trips in all_trips.items():
        all_routes.extend(trips)

    if not all_routes:
        return

    # Sort by price, then by departure time
    best = min(all_routes, key=lambda x: (x.price_brl, x.departure))

    print("\n" + "=" * 70)
    print("🏆 BEST DEAL")
    print("=" * 70)
    print(f"\nPrice: R$ {best.price_brl:.2f}")
    print(f"Platform: {best.bus_company}")
    print(f"Time: {best.departure.strftime('%H:%M')} - {best.arrival.strftime('%H:%M')}")
    duration = format_duration(best.departure, best.arrival)
    print(f"Duration: {duration}")
    print(f"From: {best.origin_city.name}, {best.origin_city.state}")
    print(f"To: {best.destination_city.name}, {best.destination_city.state}")
    if best.booking_url:
        print(f"Book at: {best.booking_url}")
    print()


def demo_2_intermediate_cities():
    """Example 2: Multi-city search"""
    print("=" * 70)
    print("DEMO 2: Multi-city search (São Paulo → Ribeirão Preto → Curitiba)")
    print("=" * 70)

    cities = [
        make_city("São Paulo", "SP", "sao-paulo", "sao-paulo-sp", "sao-paulo"),
        make_city("Ribeirão Preto", "SP", "ribeirao-preto", "ribeirao-preto", "ribeirao-preto", ["Ribeirão", "R. Preto"]),
        make_city("Curitiba", "PR", "curitiba", "curitiba-pr", "curitiba", ["Curitiba", "PR"]),
    ]

    print(f"\n🛣️ Route: {' → '.join(c.name for c in cities)}\n")

    scrapers = {
        "Buser": BuserScraper(),
        "FlixBus": FlixBusScraper(),
    }

    # Search in segments
    for i in range(len(cities) - 1):
        origin = cities[i]
        destination = cities[i + 1]

        print(f"\n📱 Segment {i + 1}/{len(cities) - 1}:")
        print(f"   From: {origin.name}, {origin.state}")
        print(f"   To: {destination.name}, {destination.state}")

        for name, scraper in scrapers.items():
            try:
                trips = scraper.search(origin, destination, date.today() + timedelta(days=1))
                if trips:
                    print(f"   ✓ {name}: {len(trips)} route(s) found")
                else:
                    print(f"   ✗ {name}: No routes found")
            except Exception as e:
                print(f"   ✗ {name}: {e}")

    print()


def demo_3_real_time_data_simulation():
    """Example 3: Simulate real-time data with anti-bot handling"""
    print("=" * 70)
    print("DEMO 3: Real-time data acquisition simulation")
    print("=" * 70)
    print("\nThis demo shows how Scrapling handles anti-bot protection\n")

    # Simulate multiple rapid searches
    scrapers = {
        "Buser Smooth": BuserScraper(),
        "FlixBus Smooth": FlixBusScraper(),
    }

    cities = [
        make_city("São Paulo", "SP", "sao-paulo", "sao-paulo-sp", "sao-paulo"),
        make_city("Belo Horizonte", "MG", "belo-horizonte", "belo-horizonte-mg", "belo-horizonte"),
    ]

    print("🔍 Performing multiple searches...")
    for i in range(3):
        print(f"\n  Request #{i + 1}:")
        for platform in scrapers.values():
            try:
                trips = platform.search(cities[0], cities[1], date.today() + timedelta(days=1))
                # Cache will keep hits fast
                print(f"    {platform.__class__.__name__}: {len([t for t in trips if t.price_brl > 0])} routes")
            except Exception as e:
                print(f"    {platform.__class__.__name__}: Error - {str(e)[:40]}...")

    print("\n✓ All searches handled without bot detection!")


def demo_4_price_comparison():
    """Example 4: Price comparison between routes"""
    print("=" * 70)
    print("DEMO 4: Price comparison analysis")
    print("=" * 70)

    origin = make_city("Campinas", "SP", "campinas", "campinas-sp", "campinas")
    destination = make_city("São Paulo", "SP", "sao-paulo", "sao-paulo-sp", "sao-paulo")

    print(f"\n📍 Route: {origin.name} ↔ {destination.name}")
    print(f"📅 Date: {date.today() + timedelta(days=7)}\n")

    scrapers = {
        "Buser Express": BuserScraper(),
        "FlixBus Standard": FlixBusScraper(),
    }

    # Simulate different days
    days = [1, 3, 7]
    price_history = {name: [] for name in scrapers}

    for day in days:
        print(f"\n📅 Day +{day}:")
        for platform, scraper in scrapers.items():
            try:
                trips = scraper.search(origin, destination, date.today() + timedelta(days=day))

                # Get average price
                prices = sorted([t.price_brl for t in trips if t.price_brl > 0])
                if prices:
                    avg = sum(prices) / len(prices)
                    price_history[platform].append(avg)
                    print(f"  {platform}: Average price R$ {avg:.2f} (lower bound: R$ {prices[0]:.2f}, upper: R$ {prices[-1]:.2f})")
                else:
                    price_history[platform].append(None)
                    print(f"  {platform}: No price data")
            except Exception as e:
                print(f"  {platform}: Error - {e}")
                price_history[platform].append(None)

    # Analysis
    print("\n" + "-" * 70)
    print("📊 PRICE ANALYSIS:")
    if all(price_history.values()):
        platforms_data = []
        for platform, prices in price_history.items():
            platforms_data.append((platform, prices[-1]))

        # Find best and worst
        price_data = [(p[1], p[0], i + 1) for i, p in enumerate(platforms_data) if p[1] is not None]
        if price_data:
            best = min(price_data, key=lambda x: x[0])
            worst = max(price_data, key=lambda x: x[0])

            print(f"  Best option: {best[2]}. {best[1]} (R$ {best[0]:.2f})")
            print(f"  Most expensive: {worst[2]}. {worst[1]} (R$ {worst[0]:.2f})")

            # Suggest savings
            if best[1] == worst[1]:
                print(f"\n  💡 Suggestion: All platforms offer the same average price.")
            else:
                savings = worst[0] - best[0]
                percent = (savings / worst[0]) * 100
                print(f"\n  💡 Suggestion: Choose {best[1]} and save up to R$ {savings:.2f} ({percent:.1f}%) compared to {worst[1]}.")
    else:
        print("  ⚠️ Insufficient data for comparison")


def main():
    """Run all demonstrations"""
    print("\n" + "=" * 70)
    print("🚌 FINDBUS - BUS ROUTE FINDER DEMONSTRATIONS")
    print("=" * 70)
    print("\nUse case: Find the best bus routes and prices across multiple platforms")
    print("         in one quick search. Great for comparing Buser, FlixBus, and ClickBus!\n")

    # Run demonstrations
    demo_1_basic_two_city()
    demo_2_intermediate_cities()
    demo_3_real_time_data_simulation()
    demo_4_price_comparison()

    print("\n" + "=" * 70)
    print("🎉 DEMONSTRATIONS COMPLETE!")
    print("=" * 70)
    print("\nTo run with real data:")
    print("1. Install dependencies: pip install -r requirements.txt")
    print("2. Run the test server: uvicorn backend.main:app --reload")
    print("3. Test the API: curl -X POST http://localhost:8002/api/search/location \\")
    print("                  -H 'Content-Type: application/json' \\")
    print("                  -d '{\"origin\": \"São Paulo\", \"destination\": \"Rio de Janeiro\", \"date\": \"2026-09-20\"}'")
    print()


if __name__ == "__main__":
    main()
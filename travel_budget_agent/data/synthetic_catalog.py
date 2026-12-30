"""100% synthetic travel catalog for TripLedger (zero external/real proprietary data).

All airlines, flight numbers, hotel names, rates, and travel guide entries are
fictional fixtures created purely for deterministic development, demos, and
automated golden-dataset evaluation.
"""

from __future__ import annotations

from typing import Any

SUPPORTED_DESTINATIONS: dict[str, dict[str, Any]] = {
    "LIS": {"city": "Lisbon", "country": "Portugal", "region": "Europe"},
    "TYO": {"city": "Tokyo", "country": "Japan", "region": "Asia"},
    "MEX": {"city": "Mexico City", "country": "Mexico", "region": "North America"},
    "BCN": {"city": "Barcelona", "country": "Spain", "region": "Europe"},
    "BUE": {"city": "Buenos Aires", "country": "Argentina", "region": "South America"},
    "REK": {"city": "Reykjavik", "country": "Iceland", "region": "Europe"},
}

SYNTHETIC_FLIGHTS: dict[str, list[dict[str, Any]]] = {
    "LIS": [
        {
            "flight_id": "FL-LIS-101",
            "airline": "Aurora Air",
            "stops": 0,
            "duration_hours": 7.5,
            "base_economy_usd": 620.0,
            "refundable": False,
        },
        {
            "flight_id": "FL-LIS-204",
            "airline": "Solstice Wings",
            "stops": 1,
            "duration_hours": 10.2,
            "base_economy_usd": 495.0,
            "refundable": True,
        },
        {
            "flight_id": "FL-LIS-309",
            "airline": "Meridian Express",
            "stops": 0,
            "duration_hours": 7.2,
            "base_economy_usd": 740.0,
            "refundable": True,
        },
    ],
    "TYO": [
        {
            "flight_id": "FL-TYO-110",
            "airline": "Pacific Crest",
            "stops": 0,
            "duration_hours": 13.8,
            "base_economy_usd": 980.0,
            "refundable": False,
        },
        {
            "flight_id": "FL-TYO-218",
            "airline": "Solstice Wings",
            "stops": 1,
            "duration_hours": 17.4,
            "base_economy_usd": 790.0,
            "refundable": True,
        },
    ],
    "MEX": [
        {
            "flight_id": "FL-MEX-105",
            "airline": "Meridian Express",
            "stops": 0,
            "duration_hours": 4.9,
            "base_economy_usd": 360.0,
            "refundable": True,
        },
        {
            "flight_id": "FL-MEX-202",
            "airline": "Aurora Air",
            "stops": 1,
            "duration_hours": 7.1,
            "base_economy_usd": 285.0,
            "refundable": False,
        },
    ],
    "BCN": [
        {
            "flight_id": "FL-BCN-112",
            "airline": "Aurora Air",
            "stops": 0,
            "duration_hours": 8.1,
            "base_economy_usd": 650.0,
            "refundable": False,
        },
        {
            "flight_id": "FL-BCN-221",
            "airline": "Solstice Wings",
            "stops": 1,
            "duration_hours": 11.0,
            "base_economy_usd": 520.0,
            "refundable": True,
        },
    ],
    "BUE": [
        {
            "flight_id": "FL-BUE-108",
            "airline": "Meridian Express",
            "stops": 0,
            "duration_hours": 10.5,
            "base_economy_usd": 710.0,
            "refundable": True,
        },
        {
            "flight_id": "FL-BUE-214",
            "airline": "Solstice Wings",
            "stops": 1,
            "duration_hours": 13.6,
            "base_economy_usd": 560.0,
            "refundable": False,
        },
    ],
    "REK": [
        {
            "flight_id": "FL-REK-103",
            "airline": "Aurora Air",
            "stops": 0,
            "duration_hours": 6.1,
            "base_economy_usd": 540.0,
            "refundable": True,
        },
        {
            "flight_id": "FL-REK-207",
            "airline": "Pacific Crest",
            "stops": 1,
            "duration_hours": 9.4,
            "base_economy_usd": 450.0,
            "refundable": False,
        },
    ],
}

CABIN_PRICE_MULTIPLIER: dict[str, float] = {
    "economy": 1.0,
    "premium_economy": 1.45,
    "business": 2.6,
}

SYNTHETIC_HOTELS: dict[str, list[dict[str, Any]]] = {
    "LIS": [
        {
            "hotel_id": "HT-LIS-01",
            "name": "Casa Mirador Boutique",
            "neighborhood": "Chiado",
            "rating": 4.6,
            "nightly_rate_usd": 145.0,
            "free_cancellation": True,
            "amenities": ["wifi", "breakfast", "rooftop_terrace"],
        },
        {
            "hotel_id": "HT-LIS-02",
            "name": "Alfama Courtyard Stay",
            "neighborhood": "Alfama",
            "rating": 4.3,
            "nightly_rate_usd": 105.0,
            "free_cancellation": True,
            "amenities": ["wifi", "kitchenette"],
        },
        {
            "hotel_id": "HT-LIS-03",
            "name": "Tagus Grand Palace",
            "neighborhood": "Avenida da Liberdade",
            "rating": 4.9,
            "nightly_rate_usd": 295.0,
            "free_cancellation": True,
            "amenities": ["wifi", "spa", "pool", "breakfast"],
        },
    ],
    "TYO": [
        {
            "hotel_id": "HT-TYO-01",
            "name": "Kura Garden Inn",
            "neighborhood": "Asakusa",
            "rating": 4.5,
            "nightly_rate_usd": 115.0,
            "free_cancellation": True,
            "amenities": ["wifi", "laundry", "transit_access"],
        },
        {
            "hotel_id": "HT-TYO-02",
            "name": "Shibuya Skyline Hotel",
            "neighborhood": "Shibuya",
            "rating": 4.7,
            "nightly_rate_usd": 210.0,
            "free_cancellation": True,
            "amenities": ["wifi", "gym", "breakfast"],
        },
    ],
    "MEX": [
        {
            "hotel_id": "HT-MEX-01",
            "name": "Hotel Reforma Central",
            "neighborhood": "Roma Norte",
            "rating": 4.6,
            "nightly_rate_usd": 120.0,
            "free_cancellation": True,
            "amenities": ["wifi", "breakfast", "courtyard"],
        },
        {
            "hotel_id": "HT-MEX-02",
            "name": "Condesa Leaf Suites",
            "neighborhood": "Condesa",
            "rating": 4.4,
            "nightly_rate_usd": 88.0,
            "free_cancellation": True,
            "amenities": ["wifi", "kitchenette", "bike_rental"],
        },
    ],
    "BCN": [
        {
            "hotel_id": "HT-BCN-01",
            "name": "Eixample Sun Residence",
            "neighborhood": "Eixample",
            "rating": 4.5,
            "nightly_rate_usd": 155.0,
            "free_cancellation": True,
            "amenities": ["wifi", "breakfast", "balcony"],
        },
        {
            "hotel_id": "HT-BCN-02",
            "name": "Gracia Corner Loft",
            "neighborhood": "Gracia",
            "rating": 4.2,
            "nightly_rate_usd": 112.0,
            "free_cancellation": False,
            "amenities": ["wifi", "workspace"],
        },
    ],
    "BUE": [
        {
            "hotel_id": "HT-BUE-01",
            "name": "Palermo Soho Veranda",
            "neighborhood": "Palermo",
            "rating": 4.7,
            "nightly_rate_usd": 110.0,
            "free_cancellation": True,
            "amenities": ["wifi", "breakfast", "patio"],
        },
        {
            "hotel_id": "HT-BUE-02",
            "name": "Recoleta Classic Inn",
            "neighborhood": "Recoleta",
            "rating": 4.4,
            "nightly_rate_usd": 85.0,
            "free_cancellation": True,
            "amenities": ["wifi", "coffee_bar"],
        },
    ],
    "REK": [
        {
            "hotel_id": "HT-REK-01",
            "name": "Harbor Aurora Lodge",
            "neighborhood": "Old Harbour",
            "rating": 4.6,
            "nightly_rate_usd": 185.0,
            "free_cancellation": True,
            "amenities": ["wifi", "breakfast", "geothermal_tub"],
        },
        {
            "hotel_id": "HT-REK-02",
            "name": "Nordic Micro Rooms",
            "neighborhood": "Midborg",
            "rating": 4.2,
            "nightly_rate_usd": 130.0,
            "free_cancellation": True,
            "amenities": ["wifi", "shared_kitchen"],
        },
    ],
}

SYNTHETIC_DESTINATION_GUIDES: list[dict[str, Any]] = [
    {
        "doc_id": "guide-lis-budget",
        "destination_code": "LIS",
        "title": "Lisbon Value & Transit Playbook",
        "summary": (
            "Use the 24-hour Navegante metro/tram pass (~$8/day) to cover Alfama, Baixa, "
            "and Belem. Budget-friendly lunch menus (prato do dia) average $14-$18, with "
            "pastries and coffee under $5. Free viewpoints (miradouros) make sunset plans zero-cost."
        ),
        "daily_food_estimate_usd": 48.0,
        "daily_transit_estimate_usd": 10.0,
        "tags": ["lisbon", "portugal", "budget", "tram", "food", "miradouro", "europe"],
    },
    {
        "doc_id": "guide-tyo-budget",
        "destination_code": "TYO",
        "title": "Tokyo Smart Transit & Dining Guide",
        "summary": (
            "Load a prepaid transit IC pass (~$12/day) for Yamanote and Metro hops across "
            "Asakusa, Shibuya, and Shinjuku. Ramen shops, teishoku set lunches, and convenience "
            "store breakfasts keep daily dining near $45-$55 while leaving room for one splurge dinner."
        ),
        "daily_food_estimate_usd": 52.0,
        "daily_transit_estimate_usd": 14.0,
        "tags": ["tokyo", "japan", "ramen", "metro", "budget", "asakusa", "shibuya", "asia"],
    },
    {
        "doc_id": "guide-mex-budget",
        "destination_code": "MEX",
        "title": "Mexico City Neighborhood & Museum Tips",
        "summary": (
            "Base in Roma Norte or Condesa for walkable cafes, parks, and Metrobus access "
            "(~$7/day). Street tacos, markets, and fondas offer high-value meals (~$35/day). "
            "Book Chapultepec and Frida Kahlo museum entries early to avoid secondary resellers."
        ),
        "daily_food_estimate_usd": 38.0,
        "daily_transit_estimate_usd": 9.0,
        "tags": ["mexico city", "cdmx", "tacos", "museums", "budget", "roma", "condesa"],
    },
    {
        "doc_id": "guide-bcn-budget",
        "destination_code": "BCN",
        "title": "Barcelona Architecture & Dining Savings",
        "summary": (
            "Purchase a T-Casual 10-trip transit card (~$13 total) and reserve major Gaudi "
            "landmarks in advance. Menu del dia lunches in Gracia and Eixample save 35% compared "
            "to tourist corridors along La Rambla."
        ),
        "daily_food_estimate_usd": 55.0,
        "daily_transit_estimate_usd": 11.0,
        "tags": ["barcelona", "spain", "gaudi", "transit", "tapas", "budget", "europe"],
    },
    {
        "doc_id": "guide-bue-budget",
        "destination_code": "BUE",
        "title": "Buenos Aires Walkable Culture & Dining Guide",
        "summary": (
            "SUBE transit cards cover Subte and buses across Palermo, Recoleta, and San Telmo "
            "for ~$6/day. Parrillas, empanada shops, and specialty cafes deliver generous dining "
            "value (~$40/day), with free Sunday artisan markets in San Telmo."
        ),
        "daily_food_estimate_usd": 42.0,
        "daily_transit_estimate_usd": 8.0,
        "tags": ["buenos aires", "argentina", "palermo", "recoleta", "food", "budget", "subte"],
    },
    {
        "doc_id": "guide-rek-budget",
        "destination_code": "REK",
        "title": "Reykjavik Geothermal & Cost-Control Guide",
        "summary": (
            "Iceland dining is high-cost; combine hotel breakfasts, local bakeries, and "
            "municipal geothermal pools (~$10 entry vs. premium lagoons) to keep daily spend "
            "predictable while funding one Golden Circle or South Coast day excursion."
        ),
        "daily_food_estimate_usd": 78.0,
        "daily_transit_estimate_usd": 22.0,
        "tags": ["reykjavik", "iceland", "geothermal", "budget", "golden circle", "europe"],
    },
]

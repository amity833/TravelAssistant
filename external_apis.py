"""Wrappers for the external (keyless, free) APIs used for data augmentation.

- Open-Meteo geocoding + forecast: weather/climate data.
- CountriesNow: capital + currency.

All functions are defensive: on any network/parse error they return None so
the caller can fall back to general LLM knowledge.
"""

import requests

import config

WMO_WEATHER_CODES = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "depositing rime fog",
    51: "light drizzle",
    53: "moderate drizzle",
    55: "dense drizzle",
    56: "light freezing drizzle",
    57: "dense freezing drizzle",
    61: "slight rain",
    63: "moderate rain",
    65: "heavy rain",
    66: "light freezing rain",
    67: "heavy freezing rain",
    71: "slight snow fall",
    73: "moderate snow fall",
    75: "heavy snow fall",
    77: "snow grains",
    80: "slight rain showers",
    81: "moderate rain showers",
    82: "violent rain showers",
    85: "slight snow showers",
    86: "heavy snow showers",
    95: "thunderstorm",
    96: "thunderstorm with slight hail",
    99: "thunderstorm with heavy hail",
}


def geocode(destination):
    """Resolve a place name to lat/lon/country via Open-Meteo geocoding.

    Returns a dict {"name", "country", "latitude", "longitude"} or None.
    """
    try:
        resp = requests.get(
            config.OPEN_METEO_GEOCODING_URL,
            params={"name": destination, "count": 5, "language": "en", "format": "json"},
            timeout=config.EXTERNAL_API_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        results = resp.json().get("results")
        if not results:
            return None

        best = max(results, key=lambda r: r.get("population") or 0)
        return {
            "name": best["name"],
            "country": best.get("country"),
            "latitude": best["latitude"],
            "longitude": best["longitude"],
        }
    except (requests.RequestException, KeyError, ValueError):
        return None


def get_weather_forecast(latitude, longitude, days_from_now):
    """Fetch the forecast for a specific day offset (0-15) from Open-Meteo.

    Returns a dict {"date", "temp_min", "temp_max", "description"} or None.
    """
    try:
        resp = requests.get(
            config.OPEN_METEO_FORECAST_URL,
            params={
                "latitude": latitude,
                "longitude": longitude,
                "daily": "temperature_2m_max,temperature_2m_min,weathercode",
                "timezone": "auto",
                "forecast_days": config.FORECAST_HORIZON_DAYS + 1,
            },
            timeout=config.EXTERNAL_API_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        daily = resp.json()["daily"]

        index = max(0, min(days_from_now, len(daily["time"]) - 1))
        code = daily["weathercode"][index]
        return {
            "date": daily["time"][index],
            "temp_min": daily["temperature_2m_min"][index],
            "temp_max": daily["temperature_2m_max"][index],
            "description": WMO_WEATHER_CODES.get(code, "unknown conditions"),
        }
    except (requests.RequestException, KeyError, IndexError, ValueError):
        return None


def get_country_info(country_name):
    """Fetch capital/currency for a country via the CountriesNow API.

    Returns a dict {"name", "capital", "currency"} or None.
    """
    if not country_name:
        return None

    try:
        capital_resp = requests.post(
            f"{config.COUNTRIES_NOW_BASE_URL}/capital",
            json={"country": country_name},
            timeout=config.EXTERNAL_API_TIMEOUT_SECONDS,
        )
        currency_resp = requests.post(
            f"{config.COUNTRIES_NOW_BASE_URL}/currency",
            json={"country": country_name},
            timeout=config.EXTERNAL_API_TIMEOUT_SECONDS,
        )
        capital_resp.raise_for_status()
        currency_resp.raise_for_status()
        capital_data = capital_resp.json()
        currency_data = currency_resp.json()
        if capital_data.get("error") or currency_data.get("error"):
            return None

        return {
            "name": capital_data["data"]["name"],
            "capital": capital_data["data"]["capital"],
            "currency": currency_data["data"]["currency"],
        }
    except (requests.RequestException, KeyError, ValueError, TypeError):
        return None

"""Configuration and constants for the Travel Assistant."""

import os

from dotenv import load_dotenv

load_dotenv()

GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")

# Models (env-overridable in case a model gets deprecated/renamed on Groq).
ROUTER_MODEL = os.environ.get("ROUTER_MODEL", "llama-3.1-8b-instant")
RESPONSE_MODEL = os.environ.get("RESPONSE_MODEL", "llama-3.3-70b-versatile")
SUMMARY_MODEL = os.environ.get("SUMMARY_MODEL", "llama-3.1-8b-instant")

# LLM call retry settings.
MAX_RETRIES = 2
RETRY_BACKOFF_SECONDS = 1.0

# External API settings.
EXTERNAL_API_TIMEOUT_SECONDS = 5
OPEN_METEO_GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
COUNTRIES_NOW_BASE_URL = "https://countriesnow.space/api/v0.1/countries"
FORECAST_HORIZON_DAYS = 15

# Conversation history management.
KEEP_RECENT_MESSAGES = 6
SUMMARY_BATCH_SIZE = 6

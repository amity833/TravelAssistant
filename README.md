# Atlas — Travel Assistant

A conversational travel planning assistant built with a Streamlit chat UI, the Groq LLM API,
and two free external APIs (Open-Meteo for weather, CountriesNow for country facts).

## Setup

1. Create a virtual environment and install dependencies:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. Get a free API key from [console.groq.com](https://console.groq.com).

3. Copy `.env.example` to `.env` and fill in `GROQ_API_KEY`.

## Run

```bash
streamlit run app.py
```

Open the URL Streamlit prints (usually http://localhost:8501).

## What it does

- Handles destination recommendations, packing suggestions, local attractions, and full
  multi-day itineraries (with a chain-of-thought reasoning step you can expand in the UI).
- Maintains a "trip profile" (destination, dates, budget, interests, travelers) and a running
  conversation summary, so it remembers context across turns without re-asking.
- Augments answers with live weather (Open-Meteo) and country info (CountriesNow) when
  relevant and available, and clearly flags when it's falling back to general knowledge.
- Degrades gracefully: external API failures produce a visible "may not be fully accurate"
  notice, and LLM failures show a friendly retry message without corrupting the conversation.

See [PROMPT_ENGINEERING_NOTES.md](PROMPT_ENGINEERING_NOTES.md) for design rationale and
[transcripts/sample_conversations.md](transcripts/sample_conversations.md) for example
conversations.

## Project structure

```
app.py              # Streamlit UI
assistant.py        # Orchestration: routing, data fetch, response generation, history mgmt
llm_client.py       # Groq wrapper: retries, JSON parsing, chain-of-thought parsing
external_apis.py    # Open-Meteo (geocoding + forecast) + REST Countries
prompts.py          # All system prompts and templates
config.py           # Models, thresholds, API endpoints
```

## Possible future improvements

- **Persist conversation state.** `history`, `profile`, and `summary` currently live only
  in Streamlit's `session_state` — a page refresh, new session, or app restart wipes
  everything. The data model already separates "facts" (trip profile) from "narrative"
  (history + summary), so persistence would be additive rather than a redesign: serialize
  these to a session-keyed store (e.g., SQLite or Redis) and restore them on load.
- **Extend chain-of-thought beyond itineraries.** `itinerary_planning` is currently the
  only intent with an explicit `<thinking>` step. `destination_recommendation` is a
  similarly multi-step judgment call (constraints → candidate destinations → filter/rank)
  and could benefit from a lighter CoT in the same style. It's also worth adding a short
  one-shot example inside `ITINERARY_COT_PROMPT` — small models occasionally write a
  near-empty `<thinking>` block instead of reasoning through all five steps.

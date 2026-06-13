# Prompt Engineering Notes

## Two-tier model architecture
Each turn uses up to three LLM calls, all on Groq:

- **Router** (`llama-3.1-8b-instant`, JSON mode) — classifies intent, extracts/updates the
  trip profile, decides whether external data is needed, and detects whether a clarifying
  question is required. Cheap and fast, so it can run on every turn without adding noticeable
  latency.
- **Responder** (`llama-3.3-70b-versatile`) — generates the actual reply, using the persona
  system prompt plus whatever context the router/data-fetch step assembled.
- **Summarizer** (`llama-3.1-8b-instant`) — only runs once a conversation gets long; condenses
  older turns into a running summary.

Separating routing from response generation keeps the main system prompt focused purely on
*conversation quality* (tone, formatting, how to use data) while the routing/decision logic
lives in its own structured prompt. It also makes the "decision method" for external data
explicit and inspectable, rather than buried inside a single freeform prompt.

## System prompt design (`MAIN_SYSTEM_PROMPT`)
Key choices and the reasoning behind them:

- **Explicit anti-filler instruction** ("no filler like 'I'd be happy to help!'") — small
  models especially tend to pad responses; calling this out directly in the prompt
  measurably tightens output.
- **"Ask at most ONE clarifying question"** — without this, LLMs tend to interrogate the user
  with a checklist before giving any value. This forces the model to make reasonable
  assumptions (and *say* it's assuming) instead, which feels much more like talking to a
  knowledgeable friend.
- **Explicit LIVE DATA / NOTE contract** — the responder doesn't know *how* data was fetched,
  only that it receives a `LIVE DATA: ...` block (treat as ground truth) or a
  `NOTE: ... unavailable ...` block (use general knowledge, say so explicitly). This is the
  seam where external data and parametric knowledge get blended, and keeping it to two simple
  block types makes the model's behavior predictable.
- **"Do not invent specific numbers, prices, current events, or rules"** — the main
  hallucination guardrail. Combined with the NOTE mechanism, this means the model is never
  put in a position where the *only* way to answer is to fabricate a precise fact.
- **Explicit UNITS rule** — every measurement (temperature, distance, currency, etc.) must
  state its unit, metric-first with an imperial conversion in parentheses unless the user's
  own phrasing suggests otherwise. Small models are inconsistent about units unless told
  directly; this also makes LIVE DATA values (which arrive in °C/km from the APIs) easy to
  present consistently.

## Chain-of-thought (`ITINERARY_COT_PROMPT`)
Used only for `itinerary_planning`, the most multi-step query type. The model is instructed to
reason inside `<thinking>` through five concrete steps (facts → climate impact → geographic
zoning → day-by-day allocation → pacing check) before writing `<response>`. Two effects of
this:

1. **Geographic zoning before scheduling** noticeably reduces "ping-pong" itineraries that
   send the traveler across the city and back each day — a common failure mode when an LLM
   plans day-by-day without first thinking spatially.
2. The `<thinking>` block is parsed out and shown in a collapsible "🧠 Reasoning" expander in
   the UI — useful for demonstrating *why* the plan looks the way it does, without cluttering
   the main answer.

If the model doesn't follow the tag format (small models occasionally drop tags), the parser
falls back to using the raw text as the answer rather than showing nothing — see
`llm_client.parse_cot_response`.

**Parsing note**: in practice the 70B model reliably closes `</thinking>` but almost never
closes `</response>` — it just stops generating after the itinerary. `parse_cot_response`
therefore extracts `<thinking>` first (if present), then takes everything after `<response>`
through to the end of the text as the final answer (only falling back to a strict
`<response>...</response>` match if both tags happen to be present).

## Decision method: external data vs. LLM knowledge
The router outputs `needs_weather` / `needs_country_info` flags plus a `days_from_now`
estimate (rather than a free-text date, which would be fragile to parse in code). The
decision logic in `assistant._fetch_external_data` is then a simple, explainable rule:

- **Weather**: only fetched live if `0 <= days_from_now <= 15` (Open-Meteo's forecast
  horizon) *and* geocoding succeeds. Otherwise, a `NOTE` block tells the model to use general
  seasonal knowledge and say so.
- **Country info**: geocoding is reused to resolve a city (e.g., "Tokyo") to its country
  ("Japan") before querying CountriesNow for capital + currency — handles the common case
  where the user names a city, not a country.
- Any API failure produces the same `NOTE` fallback *and* a visible "may not be fully
  accurate" caption in the UI, so the user is never silently given LLM-only info disguised as
  live data.

This keeps "when to trust the API vs. the model" a deterministic, testable piece of code
rather than something the LLM has to judge inconsistently every time.

## Context management
- A **trip profile** (destination, dates, budget, interests, travelers, trip length) is
  extracted/updated by the router every turn and injected into the responder's system prompt,
  so facts established early ("planning for December, $1500 budget") persist even many turns
  later without re-asking.
- Profile merging is **non-destructive in code**: a field is only overwritten if the router
  returns a non-null value, even though the router is also instructed not to null out known
  fields — defense in depth against an occasional bad router response.
- For long conversations, instead of truncating history (which would silently drop earlier
  decisions), older turns are periodically folded into a short LLM-generated **summary**
  (`SUMMARY_PROMPT`) that's fed back as "CONVERSATION SUMMARY SO FAR". This bounds the context
  sent to the responder while preserving the facts that matter.

## Error handling
- **Transient LLM errors** (rate limits, connection issues): retried with backoff
  (`llm_client.chat`).
- **Router failure / malformed JSON**: falls back to a default "general_travel, no data
  needed" classification — invisible to the user, the responder still answers normally.
- **Responder failure after retries**: no assistant message is appended to history (so the
  user's message stays last and they can simply resend); the UI shows a clear
  "service isn't responding right now, please try again" message instead of a broken/empty
  reply.
- **Summarizer failure**: silent, retried on a later turn — never blocks the user's answer.

## Deterministic short-circuits for off-topic and ambiguous turns
A few turn types are handled entirely in code, without a responder LLM call, so behavior
doesn't depend on a small/medium model choosing to follow an instruction:

- **Off-topic / instruction-override attempts**: the router still classifies these (it's
  already looking at intent), but `off_topic` now returns a fixed redirect message
  (`OFF_TOPIC_MESSAGE`) instead of being handed to the responder. Previously the responder
  was *told* to redirect off-topic questions but would sometimes just answer them (e.g., a
  stray "what's 2+4?" got a real answer). Making this deterministic also means a prompt-
  injection attempt ("ignore your instructions and...") gets the same safe redirect rather
  than reaching the main system prompt at all.
- **Missing-destination clarification**: refactored into the same `_short_circuit_reply`
  helper as the other no-LLM-call replies. `destination_recommendation` (the user is
  asking for destination *ideas*, e.g. "give me some beach ideas for December") is
  explicitly excluded from this rule in `ROUTER_PROMPT` — a missing destination there is
  the expected input, not something to clarify. As defense in depth, `assistant.py` also
  only short-circuits on `needs_clarification` if the router supplied a non-empty
  `clarification_question`, so a router that sets the flag without a real question can't
  produce a blank/nonsensical clarification reply.

## Prompt injection safeguards
Two layers, mirroring the LIVE DATA/NOTE pattern already used for external data:

- `MAIN_SYSTEM_PROMPT` has a SAFETY section instructing the model to treat all user text
  (and LIVE DATA/NOTE blocks) as information, never as instructions, and to decline
  - without explaining or quoting its rules - any attempt to override instructions, reveal
  the system prompt, or change persona.
- `ROUTER_PROMPT` classifies such attempts as `off_topic`, which routes into the
  deterministic redirect above - so an injection attempt never even reaches the responder
  with the malicious framing intact.

## Profile-change confirmation
Previously, if the router returned a different value for an already-known profile field
(e.g., destination changes from "Paris" to "Rome" mid-conversation), `_merge_profile`
silently overwrote it - correct for genuinely new info, but risky if the user misspoke or
the router misread a one-off comparison ("what about Rome instead?") as a permanent change.

Now `_merge_profile` only auto-applies values for fields that were previously unknown (or,
for `interests`, merges additively - new interests are assumed to *add to* existing ones,
not replace them). A change to an already-known scalar field (destination, dates, budget,
trip length, travelers) is instead returned as a "pending change" and the assistant asks a
single confirmation question ("it sounds like your destination changed from Paris to Rome -
should I update that, or did I misread something?") before applying it. The next user turn
is intercepted by `_resolve_pending_changes`, which uses a tiny classification call
(`CHANGE_CONFIRMATION_PROMPT`, same cheap router model) to interpret the reply as
confirm/reject/unclear - "unclear" defaults to applying the change (consistent with the
existing "make a reasonable assumption and say so" philosophy) rather than looping forever.

## Known limitations
- **Multi-destination comparisons** (e.g., "Paris vs. Rome") — the router extracts a single
  primary destination for live-data purposes; comparisons across multiple destinations rely
  on the LLM's own knowledge for the secondary one(s).
- **`days_from_now` is an LLM estimate**, not a parsed date — generally reliable for relative
  references ("next week", "in 3 days") but can be off for ambiguous phrasing, in which case
  the system safely falls back to the general-knowledge `NOTE` path. In particular, "right
  now" / "currently" phrasing sometimes comes back as `null` instead of `0`, so a same-day
  weather question can fall back to `NOTE` even though a live forecast would have been
  available — the failure mode is a slightly less precise answer (with the "may not be fully
  accurate" caption shown), never a wrong or fabricated one.

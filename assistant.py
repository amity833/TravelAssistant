"""Core orchestration for the Travel Assistant: routing, data augmentation,
chain-of-thought responses, and conversation history management."""

import config
import external_apis
import llm_client
import prompts

PROFILE_FIELDS = [
    "destination",
    "trip_length_days",
    "season_or_dates",
    "budget",
    "interests",
    "travelers",
]

# Fields where a change to an already-known value is confirmed with the user before
# being applied (it likely signals either a typo or an intentional change). "interests"
# is deliberately excluded - new interests are merged additively, not treated as conflicts.
CONFIRM_ON_CHANGE_FIELDS = {"destination", "trip_length_days", "season_or_dates", "budget", "travelers"}

FIELD_LABELS = {
    "destination": "destination",
    "trip_length_days": "trip length",
    "season_or_dates": "travel dates",
    "budget": "budget",
    "travelers": "travelers",
}

GENERIC_LLM_ERROR = (
    "Sorry, the travel assistant service isn't responding right now. "
    "Please try again in a little while."
)

DATA_UNAVAILABLE_NOTICE = (
    "Couldn't fetch live data for part of this request — the answer below uses "
    "general knowledge and may not be fully accurate or up to date."
)


class TravelAssistant:
    def __init__(self, api_key):
        self.client = llm_client.get_client(api_key)
        self.history = []  # full raw transcript: [{"role", "content", "reasoning"}]
        self.profile = {field: None for field in PROFILE_FIELDS}
        self.summary = ""
        self.summarized_count = 0  # how many of self.history are folded into self.summary
        self.pending_changes = None  # list of {"field","old","new"} awaiting user confirmation

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def send_message(self, user_message):
        """Process one user turn. Returns a dict with keys:
        content, reasoning, notice, error, summarized.
        """
        self.history.append({"role": "user", "content": user_message, "reasoning": None})

        if self.pending_changes:
            return self._resolve_pending_changes(user_message)

        classification = self._route()

        if classification.get("intent") == "off_topic":
            return self._short_circuit_reply(prompts.OFF_TOPIC_MESSAGE)

        changes = self._merge_profile(classification.get("updated_profile") or {})
        if changes:
            return self._ask_change_confirmation(changes)

        clarification_question = classification.get("clarification_question")
        if classification.get("needs_clarification") and clarification_question:
            return self._short_circuit_reply(clarification_question)

        data_blocks_text, notice = self._fetch_external_data(classification)
        is_itinerary = classification.get("intent") == "itinerary_planning"

        system_prompt = prompts.build_response_system_prompt(
            trip_profile_text=self._profile_text(),
            summary_text=self.summary,
            data_blocks_text=data_blocks_text,
            is_itinerary=is_itinerary,
        )
        messages = [{"role": "system", "content": system_prompt}] + self._llm_history()

        raw = llm_client.chat(self.client, config.RESPONSE_MODEL, messages)
        if raw is None:
            return {
                "content": None,
                "reasoning": None,
                "notice": None,
                "error": GENERIC_LLM_ERROR,
                "summarized": False,
            }

        if is_itinerary:
            reasoning, content = llm_client.parse_cot_response(raw)
        else:
            reasoning, content = None, raw.strip()

        self.history.append({"role": "assistant", "content": content, "reasoning": reasoning})
        result = {"content": content, "reasoning": reasoning, "notice": notice, "error": None, "summarized": False}
        self._maybe_summarize(result)
        return result

    # ------------------------------------------------------------------
    # Routing
    # ------------------------------------------------------------------
    def _route(self):
        context = "TRIP PROFILE:\n" + self._profile_text()
        if self.summary:
            context += "\n\nCONVERSATION SUMMARY SO FAR:\n" + self.summary

        messages = [{"role": "system", "content": prompts.ROUTER_PROMPT + "\n\n" + context}]
        messages += self._llm_history()

        raw = llm_client.chat(self.client, config.ROUTER_MODEL, messages, json_mode=True)
        parsed = llm_client.parse_json_response(raw)
        return parsed if parsed is not None else self._default_classification()

    def _default_classification(self):
        return {
            "intent": "general_travel",
            "destination": self.profile.get("destination"),
            "time_reference": None,
            "days_from_now": None,
            "needs_weather": False,
            "needs_country_info": False,
            "needs_clarification": False,
            "clarification_question": None,
            "updated_profile": {},
        }

    # ------------------------------------------------------------------
    # Data augmentation (decision method: external data vs LLM knowledge)
    # ------------------------------------------------------------------
    def _fetch_external_data(self, classification):
        destination = classification.get("destination") or self.profile.get("destination")
        needs_weather = bool(classification.get("needs_weather") and destination)
        needs_country = bool(classification.get("needs_country_info") and destination)

        if not (needs_weather or needs_country):
            return None, None

        geo = external_apis.geocode(destination)
        blocks = []
        unavailable = False

        if needs_weather:
            days = classification.get("days_from_now")
            forecast = None
            if geo and isinstance(days, (int, float)) and 0 <= days <= config.FORECAST_HORIZON_DAYS:
                forecast = external_apis.get_weather_forecast(geo["latitude"], geo["longitude"], int(days))

            if forecast:
                blocks.append(
                    f"LIVE DATA: weather for {destination} on {forecast['date']}: "
                    f"{forecast['temp_min']}-{forecast['temp_max']}°C, {forecast['description']}."
                )
            else:
                time_ref = classification.get("time_reference") or "the requested time"
                blocks.append(
                    f"NOTE: live forecast unavailable for {destination} ({time_ref}) — "
                    f"use general seasonal climate knowledge and say it's typical/historical, "
                    f"not a live forecast."
                )
                unavailable = True

        if needs_country:
            country_name = (geo.get("country") if geo else None) or destination
            info = external_apis.get_country_info(country_name)
            if info:
                blocks.append(
                    f"LIVE DATA: country info for {info['name']}: capital {info['capital']}, "
                    f"currency {info['currency']}."
                )
            else:
                blocks.append(
                    f"NOTE: country info unavailable for {destination} — use general "
                    f"knowledge and tell the user to verify currency/visa/language details."
                )
                unavailable = True

        notice = DATA_UNAVAILABLE_NOTICE if unavailable else None
        return "\n".join(blocks), notice

    # ------------------------------------------------------------------
    # Conversation history management (summarization, no truncation)
    # ------------------------------------------------------------------
    def _maybe_summarize(self, result):
        unsummarized = len(self.history) - self.summarized_count
        if unsummarized <= config.KEEP_RECENT_MESSAGES + config.SUMMARY_BATCH_SIZE:
            return

        batch = self.history[self.summarized_count : self.summarized_count + config.SUMMARY_BATCH_SIZE]
        batch_text = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in batch)
        prev_summary = self.summary or "(none yet)"

        messages = [
            {"role": "system", "content": prompts.SUMMARY_PROMPT},
            {
                "role": "user",
                "content": f"PREVIOUS SUMMARY:\n{prev_summary}\n\nOLDER MESSAGES:\n{batch_text}",
            },
        ]
        new_summary = llm_client.chat(self.client, config.SUMMARY_MODEL, messages)
        if new_summary is None:
            return  # silent failure; retry on a future turn

        self.summary = new_summary.strip()
        self.summarized_count += config.SUMMARY_BATCH_SIZE
        result["summarized"] = True

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _merge_profile(self, updated_profile):
        """Apply new info for fields that aren't known yet. For fields that already
        have a *different* known value, don't overwrite - return them as pending
        changes so the caller can confirm with the user first.
        """
        changes = []
        for field in PROFILE_FIELDS:
            new_value = updated_profile.get(field)
            if not new_value:
                continue

            old_value = self.profile.get(field)
            if not old_value:
                self.profile[field] = new_value
            elif field == "interests":
                self.profile[field] = old_value + [v for v in new_value if v not in old_value]
            elif new_value != old_value:
                if field in CONFIRM_ON_CHANGE_FIELDS:
                    changes.append({"field": field, "old": old_value, "new": new_value})
                else:
                    self.profile[field] = new_value

        return changes

    def _ask_change_confirmation(self, changes):
        self.pending_changes = changes
        parts = [
            f"{FIELD_LABELS.get(c['field'], c['field'])} changed from **{c['old']}** to **{c['new']}**"
            for c in changes
        ]
        question = (
            "Just to confirm - it sounds like your " + "; and your ".join(parts) + ". "
            "Should I update that, or did I misread something?"
        )
        return self._short_circuit_reply(question)

    def _resolve_pending_changes(self, user_message):
        decision = self._classify_change_confirmation(user_message)

        if decision == "reject":
            answer = "No problem, I'll keep that as it was. What would you like to know?"
        else:
            for change in self.pending_changes:
                self.profile[change["field"]] = change["new"]
            if decision == "confirm":
                answer = "Got it, updated! What would you like to know next?"
            else:  # unclear - apply the latest info but flag the assumption
                answer = "Okay, I'll go with that - let me know if anything's off."

        self.pending_changes = None
        return self._short_circuit_reply(answer)

    def _classify_change_confirmation(self, user_message):
        messages = [
            {"role": "system", "content": prompts.CHANGE_CONFIRMATION_PROMPT},
            {"role": "user", "content": user_message},
        ]
        raw = llm_client.chat(self.client, config.ROUTER_MODEL, messages, json_mode=True)
        parsed = llm_client.parse_json_response(raw)
        return (parsed or {}).get("decision", "unclear")

    def _short_circuit_reply(self, content):
        """Append a deterministic assistant reply (no responder LLM call) and return
        the standard result dict - used for off-topic redirects, clarification
        questions, and profile-change confirmations."""
        self.history.append({"role": "assistant", "content": content, "reasoning": None})
        result = {"content": content, "reasoning": None, "notice": None, "error": None, "summarized": False}
        self._maybe_summarize(result)
        return result

    def _profile_text(self):
        lines = [f"- {field}: {value}" for field, value in self.profile.items() if value]
        return "\n".join(lines) if lines else "(nothing known yet)"

    def _llm_history(self):
        return [
            {"role": m["role"], "content": m["content"]}
            for m in self.history[self.summarized_count :]
        ]

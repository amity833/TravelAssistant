"""Streamlit chat UI for the Atlas Travel Assistant."""

import streamlit as st

import config
from assistant import TravelAssistant

st.set_page_config(page_title="Atlas - Travel Assistant", page_icon="🧭", layout="centered")

st.title("🧭 Atlas — Travel Assistant")
st.caption("Ask about destinations, packing, local attractions, or full itineraries.")

# ----------------------------------------------------------------------
# Sidebar: trip profile
# ----------------------------------------------------------------------
with st.sidebar:
    st.header("Trip profile")
    profile = st.session_state.get("assistant").profile if "assistant" in st.session_state else {}
    known_fields = {k: v for k, v in profile.items() if v}
    if known_fields:
        for field, value in known_fields.items():
            if isinstance(value, list):
                value = ", ".join(str(v) for v in value)
            st.markdown(f"**{field.replace('_', ' ').title()}:** {value}")
    else:
        st.caption("Nothing known yet — start chatting!")

    st.divider()
    if st.button("Reset conversation"):
        st.session_state.pop("assistant", None)
        st.rerun()

if not config.GROQ_API_KEY:
    st.error(
        "No Groq API key configured. Add `GROQ_API_KEY` to a `.env` file "
        "(see `.env.example`) — get a free key at console.groq.com."
    )
    st.stop()

# ----------------------------------------------------------------------
# Assistant instance (persisted in session state)
# ----------------------------------------------------------------------
if "assistant" not in st.session_state:
    st.session_state.assistant = TravelAssistant(config.GROQ_API_KEY)

assistant = st.session_state.assistant

# ----------------------------------------------------------------------
# Render conversation history
# ----------------------------------------------------------------------
if not assistant.history:
    with st.chat_message("assistant"):
        st.markdown(
            "Hi! I'm Atlas 🧭 — tell me about a trip you're planning, or ask me "
            "about destinations, packing, local attractions, or a full itinerary."
        )

for msg in assistant.history:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])
        if msg.get("reasoning"):
            with st.expander("🧠 Reasoning"):
                st.markdown(msg["reasoning"])
        if msg.get("notice"):
            st.caption(f"⚠️ {msg['notice']}")
        if msg.get("summarized"):
            st.caption("📝 Condensed earlier conversation to stay within context limits")

# ----------------------------------------------------------------------
# Chat input
# ----------------------------------------------------------------------
user_input = st.chat_input("Ask me about destinations, packing, attractions, itineraries...")
if user_input:
    with st.chat_message("user"):
        st.markdown(user_input)

    with st.chat_message("assistant"):
        with st.spinner("Thinking..."):
            result = assistant.send_message(user_input)

        if result["error"]:
            st.error(result["error"])
        else:
            st.markdown(result["content"])
            if result["reasoning"]:
                with st.expander("🧠 Reasoning"):
                    st.markdown(result["reasoning"])
            if result["notice"]:
                st.caption(f"⚠️ {result['notice']}")
                assistant.history[-1]["notice"] = result["notice"]
            if result["summarized"]:
                st.caption("📝 Condensed earlier conversation to stay within context limits")
                assistant.history[-1]["summarized"] = True

    st.rerun()

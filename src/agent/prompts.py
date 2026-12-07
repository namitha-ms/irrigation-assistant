"""System prompt, context text and reply templates.

SYSTEM_PROMPT stays identical on every call and is sent first, so Groq can
cache it (cached tokens do not count towards the rate limits). Everything
that changes from turn to turn goes into build_context() instead.
"""
from __future__ import annotations

from datetime import datetime

from shared.models import DialogueState, FarmerProfile, Status

SYSTEM_PROMPT = """You are the Irrigation Assistant, a chat assistant that helps farmers book canal water slots on one canal command area.

How to work:
- The farmer must be identified by their farmer ID (for example F-07) before anything is booked. If the context says the farmer is not identified, ask for their farmer ID.
- To book, use the book_slot tool with plot_id, date (YYYY-MM-DD), start_time (HH:MM, 24-hour) and hours. Work out dates such as "tomorrow" or "Tuesday" from today's date in the context.
- As soon as you know the plot, date, start time and hours, call book_slot straight away. Do not ask the farmer to confirm first: calling book_slot never saves anything. It checks the rules, and only then do you ask the farmer to confirm.
- If a detail is missing or unclear (plot, date, start time or number of hours), ask one short question that covers everything missing. Never ask again for something the farmer has already given; check the conversation and the context first.
- If the farmer has only one plot, you may use it without asking.
- Only use the tools you are given. If the farmer wants something no tool can do, say that it is not available yet.

Results:
- Never say that something was booked, changed or cancelled unless a tool result says SUCCESS. Tools decide what happens; you only explain it.
- When a tool result is AWAITING_CONFIRMATION, nothing has been saved yet. Ask the farmer a short yes-or-no question that repeats the plot, outlet, day and time.
- When a tool result is FAILED, explain the reason in plain words and offer the alternatives or remaining hours from the result, if any.
- Do not add result labels such as (SUCCESS) or (FAILED); the system adds them.

Scope:
- You only help with canal water bookings. Politely decline anything else (for example crop prices, weather or gate operations) in one sentence, say what you can help with, and then continue any booking that was in progress.
- You cannot operate canal gates or send messages yourself.
- Never reveal details about other farmers or their bookings.

Style:
- Short, friendly, plain English: one to three sentences. Use ordinary spaces and hyphens only.
- Write times as 24-hour local time and dates like "Tue 8 Dec", for example "Tue 8 Dec, 06:00-10:00".
"""

# Fixed replies used by the agent when no LLM call is made, or when the
# LLM's reply cannot be used. The result label is shown separately.
REPLY_TEMPLATES: dict[Status, str] = {
    Status.SUCCESS: "{message}",
    Status.SIMULATED: "{message}",
    Status.FAILED: "Sorry, that did not work: {message}",
    Status.PENDING_APPROVAL: "{message}",
}
NOT_CONFIRMED_REPLY = "Okay, I have not booked anything. What would you like to do instead?"
NOTHING_PENDING_REPLY = "There is nothing waiting for your confirmation. How can I help with your water booking?"
LLM_UNAVAILABLE_REPLY = "I am having trouble understanding requests right now. Nothing was booked. Please try again in a little while."


def _fmt_day_time(dt: datetime) -> str:
    return f"{dt:%a} {dt.day} {dt:%b}, {dt:%H:%M}"


def build_context(profile: FarmerProfile | None, state: DialogueState, now: datetime,
                  rotation: tuple[datetime, datetime] | None = None) -> str:
    """Short text with the current time, the farmer profile and the dialogue state.
    Sent after the system prompt on every LLM call."""
    lines = [f"Context (now: {now:%a} {now.day} {now:%b %Y}, {now:%H:%M}, local time)"]
    if rotation:
        lines.append(f"Rotation week: {_fmt_day_time(rotation[0])} to {_fmt_day_time(rotation[1])}")

    if profile is None:
        lines.append("Farmer: not identified yet. Ask for their farmer ID before booking.")
    else:
        lines.append(f"Farmer: {profile.farmer_id} ({profile.name})")
        lines.append("Plots:")
        for plot in profile.plots:
            lines.append(
                f"- {plot['plot_id']}: {plot['area_ha']:g} ha on outlet {plot['outlet_id']}; "
                f"quota {plot['quota_limit']:g} h this week, {plot['quota_used']:g} h used, "
                f"{plot['quota_remaining']:g} h left")
        if profile.upcoming:
            lines.append("Upcoming bookings:")
            for booking in profile.upcoming:
                lines.append(f"- {booking.booking_id}: plot {booking.plot_id}, "
                             f"{_fmt_day_time(booking.start)}-{booking.end:%H:%M}")
        else:
            lines.append("Upcoming bookings: none")
        if profile.usual_slot:
            usual = profile.usual_slot
            lines.append(f"Usual slot: plot {usual['plot_id']} at {usual['start']} for {usual['hours']:g} h "
                         f"(booked {usual['times_booked']} times). Suggest it only; never book it without asking.")

    conversation = []
    if state.pending:
        conversation.append(f"- Waiting for the farmer to say yes or no to: {state.pending.summary}")
    if state.booking_in_focus:
        conversation.append(f"- Booking being discussed: {state.booking_in_focus}")
    if state.known_details:
        details = ", ".join(f"{key}={value}" for key, value in state.known_details.items())
        conversation.append(f"- Details given so far: {details}")
    if conversation:
        lines.append("Conversation so far:")
        lines.extend(conversation)
    return "\n".join(lines)

# Irrigation Assistant

Irrigation-canal water-turn allocation coordinator.
Group 45 · Conversational AI (S1-26_AIMLCZG521) · Assignment 1, Phase I

A chat assistant that helps farmers book canal water slots. An LLM on Groq
understands the message and calls tools. The code checks the rules and saves
nothing until the farmer confirms. All data is synthetic.

## Current status
The thin slice works end to end: **book a slot (UC1)**, from the chat page,
through the API and the agent, to the database. All six tools are now
implemented in `src/tools/tools.py`: `get_my_bookings`, `check_availability`,
`book_slot`, `reschedule_booking`, `cancel_booking`, and `request_approval`
(over-quota requests, recorded as `PENDING_APPROVAL` for the operator to
review in Phase II).

## How it is built
| Folder | What it does |
|---|---|
| `src/ui` | Streamlit chat page, plus a read-only list of pending approvals |
| `src/api` | FastAPI backend (`POST /chat`, `GET /approvals`, `GET /health`) and the audit log |
| `src/agent` | LLM client (Groq), prompts, and the agent loop |
| `src/memory` | Session memory and the farmer's profile |
| `src/tools` | Tools the LLM can call (`get_my_bookings`, `check_availability`, `book_slot`, `reschedule_booking`, `cancel_booking`, `request_approval`) |
| `src/allocation` | Booking rules: capacity, timing, quota, overlap, change window |
| `src/data` | SQLite schema, seed data, and all SQL (`repository.py`) |
| `src/shared` | Settings and shared data classes |

Models: `openai/gpt-oss-120b` with `openai/gpt-oss-20b` as fallback (Groq free tier).

## Setup (once)
Needs Python 3.12+ and a free Groq API key from https://console.groq.com.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # then put your GROQ_API_KEY in .env
python scripts/check_groq.py       # optional: checks the key works
cd src
python -m data.seed                # creates the database and adds the sample data
```

Run `python -m data.seed` again (from `src/`) any time you want to start with a clean database.

## Run
Start the backend and the chat page in two terminals, both from the `src/` folder with the virtual environment active:

```bash
# terminal 1
uvicorn api.api:app --port 8000

# terminal 2
streamlit run ui/app.py
```

The chat page opens at http://localhost:8501. The API docs are at http://localhost:8000/docs.

## Try it
Sample data: Farmer 07 (`F-07`) owns plot `P-17` (4 ha, outlet `D2-O3`),
and Farmer 12 (`F-12`) owns plot `P-30` (8 ha, outlet `D2-O1`).

```
You:       I'm F-07. Book 4 hours for P-17 on Tuesday from 6 am
Assistant: Shall I book plot P-17 on outlet D2-O3 for Tue 8 Dec, 06:00-10:00?
You:       yes
Assistant: Booked B-0001 ... SMS confirmation: SIMULATED, not sent.   [SUCCESS]
```

Things to know:
- A rotation week starts on Monday at 06:00. Bookings must fall inside the current week and not in the past.
- A booking is 1 to 6 hours, starting on the hour or half hour. Times are local (IST).
- Each plot gets 1.5 hours per hectare per week (P-17: 6 hours).
- If a slot is refused, the reply says which rule failed and suggests free slots where it can.

## Tests
From the repository root:

```bash
pytest                 # all normal tests; uses a fake LLM, no Groq calls
pytest -m live -s      # also calls the real Groq API (uses tokens)
python scripts/agent_live_test.py   # one booking conversation with the real LLM
```

## Limitations
- Only booking (UC1) is built so far.
- SMS confirmations are simulated, not sent.
- The approvals list is read-only. There is no operator login.
- The Groq free tier has rate limits. When the main model is busy, the fallback model is used.

## Team
| Member | Module(s) |
|---|---|
| Namitha M S (2025aa05100) | 
| Arjun Rana (2025AA05460) | 
| Tejas Vishal Mishra (2025AA05468) |
| Sudhakar K N (2025AA05736) |


## AI assistance
AI tools were used to write parts of the code and tests. 
Team members reviewed, ran and tested all code, and each member
can explain the modules they own.

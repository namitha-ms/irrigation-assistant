# Irrigation Assistant

Irrigation-Canal Water-Turn Allocation Coordinator

Group 45 · Conversational AI (S1-26_AIMLCZG521) · Assignment 1, Phase I

## Purpose
An LLM-powered chat assistant that helps farmers book, check, reschedule and
cancel canal water slots, while enforcing capacity and fairness rules and
preventing double allocation. All data is synthetic.

## Architecture
- Streamlit chat page (`src/ui`) talking to a FastAPI backend (`src/api`)
- Agent (`src/agent`) using an LLM on Groq with function calling
- Memory (`src/memory`), tools (`src/tools`), allocation engine (`src/allocation`)
- SQLite database (`src/data`), shared data classes and settings (`src/shared`)

See `docs/` for the design document (D2).

## Prerequisites
- Python 3.12 or later
- A free Groq API key (https://console.groq.com)

## Setup and installation
```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # then add your GROQ_API_KEY
cd src
python -m data.seed                # create and fill the database
```

## Run
From the `src/` folder, in two terminals:
```bash
uvicorn api.api:app --port 8000
streamlit run ui/app.py
```

## Expected input and output
TODO: example messages and replies (see the use cases in D1).

## Tests
```bash
pytest
```
TODO: describe the test cases and how to run the conversation tests.

## Limitations
TODO

## Team ownership
| Member | Module(s) |
|---|---|
| TODO | TODO |

See `CONTRIBUTIONS.md` for the full contribution matrix.

## AI assistance
TODO: list the AI tools used and what they were used for.

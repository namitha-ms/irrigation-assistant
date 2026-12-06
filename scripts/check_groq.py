"""Check that the Groq connection works.

Run from the repository root (with your virtual environment active):
    python scripts/check_groq.py

It reads GROQ_API_KEY, MAIN_MODEL and FALLBACK_MODEL from .env, sends one
short message to each model, and prints the reply and the tokens used.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

try:
    import groq
    from groq import Groq
except ImportError:
    sys.exit("The groq package is not installed. Run: pip install -r requirements.txt")

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

api_key = os.getenv("GROQ_API_KEY", "")
models = [os.getenv("MAIN_MODEL", "openai/gpt-oss-120b"),
          os.getenv("FALLBACK_MODEL", "openai/gpt-oss-20b")]

if not api_key or api_key.startswith("your-"):
    sys.exit("GROQ_API_KEY is missing.")

client = Groq(api_key=api_key, timeout=30)
all_ok = True

for model in models:
    print(f"\n--- {model} ---")
    try:
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": "You are a helpful assistant. Answer in one short sentence."},
                {"role": "user", "content": "Say hello to a farmer who wants to book canal water."},
            ],
            temperature=0,
            max_completion_tokens=300,
            extra_body={"reasoning_effort": "low"},
        )
        reply = (response.choices[0].message.content or "").strip()
        usage = response.usage
        print("OK")
        print(f"Reply : {reply or '(empty reply - try a higher max_completion_tokens)'}")
        print(f"Tokens: {usage.prompt_tokens} in, {usage.completion_tokens} out, {usage.total_tokens} total")
    except groq.AuthenticationError:
        all_ok = False
        print("FAILED: the API key was rejected. Check GROQ_API_KEY in .env.")
    except groq.NotFoundError:
        all_ok = False
        print("FAILED: this model is not available to your account. Check the Limits page in the Groq console.")
    except groq.RateLimitError:
        all_ok = False
        print("FAILED: rate limit reached. Wait a minute and try again.")
    except groq.APIConnectionError:
        all_ok = False
        print("FAILED: could not reach Groq. Check your internet connection.")
    except groq.APIStatusError as e:
        all_ok = False
        print(f"FAILED: Groq returned HTTP {e.status_code}: {e.message}")

print("\nAll checks passed." if all_ok else "\nSome checks failed (see above).")
sys.exit(0 if all_ok else 1)

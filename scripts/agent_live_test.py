"""Try booking use case end to end with the real LLM.

Run from the repository root, after `python -m data.seed` (from src/):
    python scripts/agent_live_test.py
"""
import sys
from pathlib import Path

# Make the packages in src/ importable when this script is run from anywhere.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from datetime import datetime
from agent.agent import Agent
from agent.llm import LLMClient
from allocation.allocation import AllocationEngine
from memory.memory import MemoryManager
from tools.tools import ToolExecutor

engine = AllocationEngine(clock=lambda: datetime(2026, 12, 7, 8, 0))
agent = Agent(LLMClient(), MemoryManager(engine=engine), ToolExecutor(engine))

for text in ["I'm F-07. Book 4 hours for plot P-17 on Tuesday from 6 am.", "yes"]:
    turn = agent.handle_message("try-1", text)
    print(f"> {text}\n{turn.response.reply}  [{turn.response.status}]  tokens={turn.tokens_used}\n")
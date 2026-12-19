import asyncio
import json
from typing import Any, AsyncIterator

from langchain.callbacks.base import AsyncCallbackHandler

# Tool name → SSE section type
_TOOL_SECTION_MAP = {
    "fetch_stock_data":              "stock",
    "run_monte_carlo_simulation":    "monte_carlo",
    "calculate_risk_metrics":        "risk",
    "analyze_option":                "options",
    "analyze_portfolio":             "portfolio",
    "run_stress_test_tool":          "stress_test",
    "compute_efficient_frontier_tool": "frontier",
    "get_financial_news":            "news",
    "export_analysis_report":        "export",
}

# Tool name → human-readable status label for the agent reasoning timeline
_TOOL_LABELS = {
    "fetch_stock_data": "Fetching market data",
    "run_monte_carlo_simulation": "Running 10,000-path Monte Carlo simulation",
    "calculate_risk_metrics": "Computing VaR, CVaR, Sharpe, drawdown",
    "explain_risk": "Interpreting risk profile",
    "rag_financial_query": "Consulting knowledge base",
    "analyze_portfolio": "Analyzing portfolio correlation",
    "run_stress_test_tool": "Stress testing against historical crisis",
    "export_analysis_report": "Exporting report",
    "get_financial_news": "Scanning news and sentiment",
    "compute_efficient_frontier_tool": "Optimizing efficient frontier",
    "get_market_movers": "Fetching market movers",
    "analyze_option": "Pricing option (Black-Scholes)",
}


def _tool_label(name: str) -> str:
    return _TOOL_LABELS.get(name, name.replace("_", " ").capitalize())


def _has_tool_calls(obj: Any) -> bool:
    """True if a streamed chunk or finished generation carries tool calls."""
    message = getattr(obj, "message", None)
    if message is None:
        return False
    return bool(getattr(message, "tool_call_chunks", None) or getattr(message, "tool_calls", None))


class _RunState:
    __slots__ = ("buffer", "streaming", "tool_call")

    def __init__(self) -> None:
        self.buffer = ""
        self.streaming = False
        self.tool_call = False


class AnalystCallbackHandler(AsyncCallbackHandler):
    """Intercepts LangChain events and pushes typed SSE events to self.queue.

    With native tool calling, each LLM turn either calls tools or is the final
    answer. Text from tool-calling turns (a short preamble at most) is dropped;
    text from the answer turn is streamed. Each turn buffers its first
    STREAM_AFTER_CHARS characters so a preamble can be discarded if tool calls
    follow, then streams live.
    """

    STREAM_AFTER_CHARS = 160

    def __init__(self) -> None:
        super().__init__()
        self.queue: asyncio.Queue[str | None] = asyncio.Queue()
        self._runs: dict[Any, _RunState] = {}

    async def _put(self, event: dict) -> None:
        await self.queue.put(json.dumps(event))

    def _state(self, run_id: Any) -> _RunState:
        return self._runs.setdefault(run_id, _RunState())

    async def on_llm_new_token(self, token: str, *, chunk: Any = None,
                               run_id: Any = None, **kwargs: Any) -> None:
        st = self._state(run_id)
        if st.tool_call:
            return
        if _has_tool_calls(chunk):
            st.tool_call = True
            st.buffer = ""
            return
        if not token:
            return
        if st.streaming:
            await self._put({"type": "token", "token": token})
            return
        st.buffer += token
        if len(st.buffer) >= self.STREAM_AFTER_CHARS:
            st.streaming = True
            await self._put({"type": "token", "token": st.buffer})
            st.buffer = ""

    async def on_llm_end(self, response: Any, *, run_id: Any = None, **kwargs: Any) -> None:
        st = self._runs.pop(run_id, None)
        if st is None or st.tool_call or not st.buffer:
            return
        generations = getattr(response, "generations", None) or []
        if any(_has_tool_calls(g) for batch in generations for g in batch):
            return  # short preamble before a tool call — not part of the answer
        await self._put({"type": "token", "token": st.buffer})

    async def on_tool_start(self, serialized: dict, input_str: str, **kwargs: Any) -> None:
        name = serialized.get("name", "")
        if not name:
            return
        await self._put({"type": "status", "tool": name, "label": _tool_label(name)})

    async def on_tool_end(self, output: str, name: str = "", **kwargs: Any) -> None:
        section = _TOOL_SECTION_MAP.get(name)
        if not section:
            return
        try:
            data = json.loads(output)
        except (json.JSONDecodeError, TypeError):
            data = {"raw": str(output)}
        if "error" not in data:
            await self._put({"type": "section", "section": section, "data": data})

    async def on_chain_end(self, outputs: dict, **kwargs: Any) -> None:
        # Only the outermost AgentExecutor chain has "output" key.
        # Sub-chains (LLM calls, tool chains) have different keys — ignore them.
        if "output" in outputs:
            await self._put({"type": "section", "section": "caveats", "data": {}})
            await self._put({"type": "done"})
            await self.queue.put(None)  # poison pill

    async def on_chain_error(self, error: Exception, **kwargs: Any) -> None:
        await self._put({"type": "error", "message": str(error)})
        await self.queue.put(None)

    async def aiter(self) -> AsyncIterator[str]:
        while True:
            item = await self.queue.get()
            if item is None:
                break
            yield item

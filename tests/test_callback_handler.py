"""Tests for api/callback_handler.py token streaming with native tool calling."""
import asyncio
import json
from types import SimpleNamespace

from api.callback_handler import AnalystCallbackHandler


def _chunk(tool_call: bool = False):
    msg = SimpleNamespace(tool_call_chunks=[{"name": "x"}] if tool_call else [], tool_calls=[])
    return SimpleNamespace(message=msg)


def _result(tool_call: bool = False):
    msg = SimpleNamespace(tool_call_chunks=[], tool_calls=[{"name": "x"}] if tool_call else [])
    return SimpleNamespace(generations=[[SimpleNamespace(message=msg)]])


def _drain(handler: AnalystCallbackHandler) -> str:
    out = []
    while not handler.queue.empty():
        event = json.loads(handler.queue.get_nowait())
        if event["type"] == "token":
            out.append(event["token"])
    return "".join(out)


def _run(coro):
    return asyncio.run(coro)


def test_short_answer_emitted_on_llm_end():
    h = AnalystCallbackHandler()

    async def go():
        for t in ["The 95% ", "VaR is 2.1%."]:
            await h.on_llm_new_token(t, chunk=_chunk(), run_id="r1")
        assert _drain(h) == ""  # still buffered
        await h.on_llm_end(_result(), run_id="r1")

    _run(go())
    assert _drain(h) == "The 95% VaR is 2.1%."


def test_long_answer_streams_live():
    h = AnalystCallbackHandler()
    long_text = "x" * (AnalystCallbackHandler.STREAM_AFTER_CHARS + 10)

    async def go():
        await h.on_llm_new_token(long_text, chunk=_chunk(), run_id="r1")
        assert _drain(h) == long_text  # flushed once past the threshold
        await h.on_llm_new_token(" more", chunk=_chunk(), run_id="r1")
        await h.on_llm_end(_result(), run_id="r1")

    _run(go())
    assert _drain(h) == " more"


def test_tool_call_turn_text_is_dropped():
    h = AnalystCallbackHandler()

    async def go():
        await h.on_llm_new_token("Let me fetch data.", chunk=_chunk(), run_id="r1")
        await h.on_llm_new_token("", chunk=_chunk(tool_call=True), run_id="r1")
        await h.on_llm_new_token("ignored", chunk=_chunk(), run_id="r1")
        await h.on_llm_end(_result(tool_call=True), run_id="r1")

    _run(go())
    assert _drain(h) == ""


def test_preamble_dropped_when_tool_calls_only_in_final_result():
    h = AnalystCallbackHandler()

    async def go():
        await h.on_llm_new_token("Checking.", chunk=_chunk(), run_id="r1")
        await h.on_llm_end(_result(tool_call=True), run_id="r1")

    _run(go())
    assert _drain(h) == ""


def test_runs_are_tracked_independently():
    h = AnalystCallbackHandler()

    async def go():
        await h.on_llm_new_token("tool turn", chunk=_chunk(tool_call=True), run_id="a")
        await h.on_llm_end(_result(tool_call=True), run_id="a")
        await h.on_llm_new_token("Final note.", chunk=_chunk(), run_id="b")
        await h.on_llm_end(_result(), run_id="b")

    _run(go())
    assert _drain(h) == "Final note."

"""
LLM model selection, kept free of heavy imports so the API can report it cheaply.

Groq retires models over time (llama-3.3-70b-versatile was removed), so the
model is overridable with GROQ_MODEL without a code change or redeploy of code.
"""
import os

DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
OPENAI_MODEL = "gpt-4o-mini"


def groq_model() -> str:
    return os.getenv("GROQ_MODEL") or DEFAULT_GROQ_MODEL


def model_label() -> str:
    """Provider/model string shown by /api/health and the UI."""
    if os.getenv("GROQ_API_KEY"):
        return f"groq/{groq_model()}"
    return f"openai/{OPENAI_MODEL}"

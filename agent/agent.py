import os
from dotenv import load_dotenv
from langchain.agents import AgentExecutor, create_tool_calling_agent
from langchain_core.messages import SystemMessage
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

from agent.tools import ALL_TOOLS
from agent.prompts import SYSTEM_PROMPT
from agent.llm_config import OPENAI_MODEL, groq_model

load_dotenv()

# ---------------------------------------------------------------------------
# LLM selection — priority: Groq (free) → OpenAI (paid fallback)
#
# Groq free tier: 14,400 req/day, no credit card required.
# Sign up: https://console.groq.com → API Keys → Create key
# Add to .env: GROQ_API_KEY=your-key-here
#
# To use OpenAI instead: set OPENAI_API_KEY and remove/unset GROQ_API_KEY.
# ---------------------------------------------------------------------------

def build_llm():
    """Create LLM once. Expensive. Call once on startup."""
    groq_key = os.getenv("GROQ_API_KEY")
    if groq_key:
        from langchain_groq import ChatGroq
        return ChatGroq(
            model=groq_model(),
            temperature=0,
            max_tokens=2000,
            api_key=groq_key,
            streaming=True,
            request_timeout=60,
        )
    from langchain_openai import ChatOpenAI
    return ChatOpenAI(model=OPENAI_MODEL, temperature=0, max_tokens=2000, streaming=True)


def make_executor(llm) -> AgentExecutor:
    """Create fresh AgentExecutor per request. Cheap — no model loading."""
    # Native tool calling: tools are sent as structured function schemas and the
    # model returns structured tool calls. Replaces the text-parsed ReAct loop —
    # gpt-oss models emit native tool calls and Groq rejects them when a request
    # carries no tools ("Tool choice is none, but model called a tool").
    # SYSTEM_PROMPT goes in as a SystemMessage, not a template string, so the
    # literal JSON braces in it are not treated as template variables.
    prompt = ChatPromptTemplate.from_messages([
        SystemMessage(content=SYSTEM_PROMPT),
        ("human", "{input}"),
        MessagesPlaceholder("agent_scratchpad"),
    ])
    agent = create_tool_calling_agent(llm=llm, tools=ALL_TOOLS, prompt=prompt)
    return AgentExecutor(
        agent=agent,
        tools=ALL_TOOLS,
        verbose=True,
        handle_parsing_errors=True,
        max_iterations=10,
        max_execution_time=120,
    )


# Keep create_agent() for backward compatibility with tests
def create_agent() -> AgentExecutor:
    return make_executor(build_llm())


def run_agent(agent_executor: AgentExecutor, user_input: str) -> str:
    """
    Run the agent with user input. Returns response string.
    On exception, returns error message string (never raises).
    """
    try:
        result = agent_executor.invoke({"input": user_input})
        return result.get("output", str(result))
    except Exception as e:
        return f"Error running agent: {e}"

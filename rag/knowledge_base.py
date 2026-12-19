"""
RAG knowledge base for financial concepts.

BM25 keyword index (rag/bm25_store.py) over a few finance reference pages.
No embedding model and no API key: keeps the API well inside a 512 MB host.

Cold start fetches and chunks the source pages once, then caches the chunks
as JSON in PERSIST_DIRECTORY so restarts skip the network fetch.
"""

import json
import os

from langchain_community.document_loaders import WebBaseLoader
from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain.schema import Document

from rag.bm25_store import BM25Store

URLS = [
    "https://en.wikipedia.org/wiki/Value_at_risk",
    "https://en.wikipedia.org/wiki/Expected_shortfall",
    "https://en.wikipedia.org/wiki/Geometric_Brownian_motion",
    "https://en.wikipedia.org/wiki/Sharpe_ratio",
    "https://en.wikipedia.org/wiki/Maximum_drawdown",
    "https://en.wikipedia.org/wiki/Fat-tailed_distribution",
    "https://en.wikipedia.org/wiki/Volatility_clustering",
    "https://en.wikipedia.org/wiki/Black%E2%80%93Scholes_model",
]

PERSIST_DIRECTORY = "./kb_cache"
COLLECTION_NAME = "financial_knowledge"


def _cache_path() -> str:
    return os.path.join(PERSIST_DIRECTORY, f"{COLLECTION_NAME}.json")


def _load_cached() -> list[Document] | None:
    try:
        with open(_cache_path(), encoding="utf-8") as f:
            rows = json.load(f)
    except (OSError, ValueError):
        return None
    if not rows:
        return None
    return [Document(page_content=r["page_content"], metadata=r.get("metadata", {})) for r in rows]


def _save_cache(docs: list[Document]) -> None:
    os.makedirs(PERSIST_DIRECTORY, exist_ok=True)
    tmp = _cache_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump([{"page_content": d.page_content, "metadata": d.metadata} for d in docs], f)
    os.replace(tmp, _cache_path())  # atomic: a crash mid-write never leaves a half cache


def get_or_create_knowledge_base() -> BM25Store:
    """
    Load cached chunks if present, else fetch URLs, split, and cache them.
    Returns a BM25Store exposing similarity_search(query, k).
    """
    cached = _load_cached()
    if cached:
        return BM25Store(cached)

    loader = WebBaseLoader(URLS)
    documents = loader.load()

    text_splitter = RecursiveCharacterTextSplitter(
        chunk_size=1000,
        chunk_overlap=200,
    )
    splits = text_splitter.split_documents(documents)
    if splits:
        _save_cache(splits)
    return BM25Store(splits)


def query_knowledge_base(vectorstore: BM25Store, query: str, k: int = 3) -> str:
    """
    Query the knowledge base. Returns top-k results as formatted string.
    Format: join docs with '\n\n---\n\n' separator.
    """
    results = vectorstore.similarity_search(query, k=k)
    return "\n\n---\n\n".join(doc.page_content for doc in results)

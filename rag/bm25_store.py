"""
In-memory BM25 keyword index with a small vector-store-like interface.

Replaces ChromaDB + a local embedding model. The embedding stack peaked at
~2 GB RSS (sentence-transformers/torch) and still ~600 MB with ONNX models —
over the 512 MB limit of the free hosting tier, so the API was OOM-killed.
BM25 needs no model at all, and for this corpus (a handful of finance
reference pages plus user uploads, heavy on exact terms like "VaR",
"Sharpe", "Black-Scholes") keyword ranking retrieves the right chunks.

Exposes the subset of the LangChain vector store API the app uses:
add_documents(), similarity_search(query, k, filter), plus id/delete helpers.
"""
from __future__ import annotations

import math
import re
import threading
from collections import Counter
from typing import Dict, Iterable, List, Optional

from langchain.schema import Document

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)*")
_STOPWORDS = frozenset(
    "a an and are as at be by for from has have in is it its of on or that the "
    "this to was were what when which who will with how does do".split()
)


def tokenize(text: str) -> List[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS]


class BM25Store:
    """Okapi BM25 over LangChain Documents. Thread-safe; index rebuilt lazily on change."""

    def __init__(self, documents: Optional[Iterable[Document]] = None,
                 k1: float = 1.5, b: float = 0.75) -> None:
        self.k1 = k1
        self.b = b
        self._docs: List[Document] = []
        self._lock = threading.Lock()
        self._dirty = True
        self._tfs: List[Counter] = []
        self._lens: List[int] = []
        self._idf: Dict[str, float] = {}
        self._avgdl = 0.0
        if documents:
            self.add_documents(list(documents))

    # ── writes ────────────────────────────────────────────────────────────────
    def add_documents(self, documents: List[Document]) -> None:
        with self._lock:
            self._docs.extend(documents)
            self._dirty = True

    def delete_where(self, where: Dict[str, object]) -> int:
        with self._lock:
            before = len(self._docs)
            self._docs = [d for d in self._docs if not _matches(d, where)]
            self._dirty = True
            return before - len(self._docs)

    # ── reads ─────────────────────────────────────────────────────────────────
    def documents_where(self, where: Dict[str, object]) -> List[Document]:
        with self._lock:
            return [d for d in self._docs if _matches(d, where)]

    def __len__(self) -> int:
        return len(self._docs)

    def similarity_search(self, query: str, k: int = 4,
                          filter: Optional[Dict[str, object]] = None) -> List[Document]:
        """Top-k documents by BM25 score; documents sharing no query term are excluded."""
        terms = tokenize(query)
        if not terms or k <= 0:
            return []
        with self._lock:
            self._rebuild_if_dirty()
            scored = []
            for i, doc in enumerate(self._docs):
                if filter and not _matches(doc, filter):
                    continue
                s = self._score(i, terms)
                if s > 0:
                    scored.append((s, i))
            scored.sort(key=lambda x: (-x[0], x[1]))
            return [self._docs[i] for _, i in scored[:k]]

    # ── internals ─────────────────────────────────────────────────────────────
    def _rebuild_if_dirty(self) -> None:
        if not self._dirty:
            return
        self._tfs = [Counter(tokenize(d.page_content)) for d in self._docs]
        self._lens = [sum(tf.values()) for tf in self._tfs]
        n = len(self._docs)
        self._avgdl = (sum(self._lens) / n) if n else 0.0
        df: Counter = Counter()
        for tf in self._tfs:
            df.update(tf.keys())
        # BM25+ style idf floor keeps very common terms non-negative
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self._dirty = False

    def _score(self, i: int, terms: List[str]) -> float:
        tf = self._tfs[i]
        dl = self._lens[i] or 1
        norm = self.k1 * (1 - self.b + self.b * dl / (self._avgdl or 1))
        score = 0.0
        for t in terms:
            f = tf.get(t)
            if f:
                score += self._idf.get(t, 0.0) * f * (self.k1 + 1) / (f + norm)
        return score


def _matches(doc: Document, where: Dict[str, object]) -> bool:
    return all(doc.metadata.get(key) == value for key, value in where.items())

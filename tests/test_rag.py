"""Tests for rag/knowledge_base.py and rag/bm25_store.py."""
import json
from unittest.mock import patch, MagicMock

from langchain.schema import Document


class TestGetOrCreateKnowledgeBase:

    def test_loads_cached_chunks_without_fetching(self, tmp_path):
        from rag import knowledge_base as kb

        cache = tmp_path / f"{kb.COLLECTION_NAME}.json"
        cache.write_text(json.dumps([
            {"page_content": "Value at risk estimates potential loss.", "metadata": {"source": "wiki"}},
        ]))

        with patch.object(kb, "PERSIST_DIRECTORY", str(tmp_path)), \
             patch("rag.knowledge_base.WebBaseLoader") as mock_loader:
            store = kb.get_or_create_knowledge_base()

        mock_loader.assert_not_called()
        hits = store.similarity_search("value at risk", k=1)
        assert hits[0].metadata["source"] == "wiki"

    def test_cold_start_fetches_and_writes_cache(self, tmp_path):
        from rag import knowledge_base as kb

        mock_loader = MagicMock()
        mock_loader.load.return_value = [
            Document(page_content="The Sharpe ratio measures risk-adjusted return.", metadata={"source": "s"}),
        ]

        with patch.object(kb, "PERSIST_DIRECTORY", str(tmp_path)), \
             patch("rag.knowledge_base.WebBaseLoader", return_value=mock_loader):
            store = kb.get_or_create_knowledge_base()

        mock_loader.load.assert_called_once()
        assert (tmp_path / f"{kb.COLLECTION_NAME}.json").exists()
        assert "Sharpe" in store.similarity_search("sharpe ratio", k=1)[0].page_content

    def test_corrupt_cache_falls_back_to_fetch(self, tmp_path):
        from rag import knowledge_base as kb

        (tmp_path / f"{kb.COLLECTION_NAME}.json").write_text("{not json")
        mock_loader = MagicMock()
        mock_loader.load.return_value = [Document(page_content="Drawdown text.", metadata={})]

        with patch.object(kb, "PERSIST_DIRECTORY", str(tmp_path)), \
             patch("rag.knowledge_base.WebBaseLoader", return_value=mock_loader):
            kb.get_or_create_knowledge_base()

        mock_loader.load.assert_called_once()


class TestQueryKnowledgeBase:

    def test_returns_joined_page_content(self):
        from rag.knowledge_base import query_knowledge_base

        doc1 = MagicMock()
        doc1.page_content = "VaR measures tail risk."
        doc2 = MagicMock()
        doc2.page_content = "CVaR is the expected shortfall."

        mock_vs = MagicMock()
        mock_vs.similarity_search.return_value = [doc1, doc2]

        result = query_knowledge_base(mock_vs, "what is VaR", k=2)

        assert "VaR measures tail risk." in result
        assert "CVaR is the expected shortfall." in result
        assert "---" in result  # separator

    def test_calls_similarity_search_with_correct_k(self):
        from rag.knowledge_base import query_knowledge_base

        mock_vs = MagicMock()
        mock_vs.similarity_search.return_value = []

        query_knowledge_base(mock_vs, "sharpe ratio", k=5)

        mock_vs.similarity_search.assert_called_once_with("sharpe ratio", k=5)

    def test_empty_results_returns_empty_string(self):
        from rag.knowledge_base import query_knowledge_base

        mock_vs = MagicMock()
        mock_vs.similarity_search.return_value = []

        result = query_knowledge_base(mock_vs, "query", k=3)
        assert result == ""


class TestBM25Store:
    """Real index, no mocks — guards the retrieval itself."""

    DOCS = [
        Document(page_content="Value at risk (VaR) estimates the maximum expected loss at a confidence level.", metadata={"id": "var"}),
        Document(page_content="The Sharpe ratio divides excess return by volatility.", metadata={"id": "sharpe"}),
        Document(page_content="Black-Scholes prices European options using volatility and time to expiry.", metadata={"id": "bs"}),
        Document(page_content="Maximum drawdown is the largest peak-to-trough decline.", metadata={"id": "mdd"}),
    ]

    def test_ranks_matching_document_first(self):
        from rag.bm25_store import BM25Store
        store = BM25Store(self.DOCS)
        assert store.similarity_search("what is value at risk", k=1)[0].metadata["id"] == "var"
        assert store.similarity_search("Black-Scholes option pricing", k=1)[0].metadata["id"] == "bs"

    def test_excludes_documents_with_no_shared_terms(self):
        from rag.bm25_store import BM25Store
        store = BM25Store(self.DOCS)
        assert store.similarity_search("cryptocurrency mining", k=4) == []

    def test_respects_k(self):
        from rag.bm25_store import BM25Store
        store = BM25Store(self.DOCS)
        assert len(store.similarity_search("volatility", k=1)) == 1

    def test_stopword_only_query_returns_nothing(self):
        from rag.bm25_store import BM25Store
        assert BM25Store(self.DOCS).similarity_search("what is the", k=3) == []

    def test_filter_and_delete(self):
        from rag.bm25_store import BM25Store
        store = BM25Store([
            Document(page_content="revenue grew", metadata={"session_id": "a"}),
            Document(page_content="revenue fell", metadata={"session_id": "b"}),
        ])
        hits = store.similarity_search("revenue", k=5, filter={"session_id": "a"})
        assert [d.page_content for d in hits] == ["revenue grew"]
        assert store.delete_where({"session_id": "a"}) == 1
        assert store.similarity_search("revenue", k=5, filter={"session_id": "a"}) == []
        assert len(store) == 1

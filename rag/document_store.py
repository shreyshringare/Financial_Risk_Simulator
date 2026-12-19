"""
Session-scoped document store for user-uploaded files.
In-process BM25 index (same engine as the knowledge base) with session_id
metadata filtering. Uploads live in memory for the life of the process —
the same lifetime they had on the hosting tier's ephemeral disk.

Supported formats: PDF, DOCX, TXT, MD, CSV.
"""
import io
import csv
from pathlib import Path
from typing import List

from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain.schema import Document

from rag.bm25_store import BM25Store

CHUNK_SIZE = 600
CHUNK_OVERLAP = 60
MAX_CHUNKS_PER_SESSION = 500  # ~300KB text; guards against memory flooding

_STORE = BM25Store()


def _get_vectorstore() -> BM25Store:
    return _STORE


def parse_document(filename: str, content: bytes) -> str:
    """
    Extract plain text from uploaded file.
    Supports: .pdf, .docx, .txt, .md, .csv
    Raises ValueError on unsupported type or parse failure.
    """
    suffix = Path(filename).suffix.lower()

    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(content))
            pages = [page.extract_text() or "" for page in reader.pages]
            return "\n\n".join(p for p in pages if p.strip())
        except Exception as e:
            raise ValueError(f"PDF parse error: {e}") from e

    elif suffix == ".docx":
        try:
            import docx
            doc = docx.Document(io.BytesIO(content))
            return "\n\n".join(p.text for p in doc.paragraphs if p.text.strip())
        except Exception as e:
            raise ValueError(f"DOCX parse error: {e}") from e

    elif suffix in (".txt", ".md"):
        try:
            return content.decode("utf-8", errors="replace")
        except Exception as e:
            raise ValueError(f"Text decode error: {e}") from e

    elif suffix == ".csv":
        try:
            text = content.decode("utf-8", errors="replace")
            reader = csv.reader(io.StringIO(text))
            rows = [", ".join(row) for row in reader]
            return "\n".join(rows)
        except Exception as e:
            raise ValueError(f"CSV parse error: {e}") from e

    else:
        raise ValueError(f"Unsupported file type: '{suffix}'. Allowed: pdf, docx, txt, md, csv.")


def _count_session_chunks(session_id: str) -> int:
    """Return current chunk count for a session."""
    return len(_get_vectorstore().documents_where({"session_id": session_id}))


def ingest_document(session_id: str, filename: str, content: bytes) -> int:
    """
    Parse, chunk, and index a document for a session.
    Returns number of chunks stored.
    Raises ValueError if session chunk cap would be exceeded.
    """
    text = parse_document(filename, content)
    if not text.strip():
        raise ValueError("Document is empty or contains no extractable text.")

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_SIZE,
        chunk_overlap=CHUNK_OVERLAP,
    )
    chunks = splitter.split_text(text)

    existing = _count_session_chunks(session_id)
    if existing + len(chunks) > MAX_CHUNKS_PER_SESSION:
        raise ValueError(
            f"Session document limit reached ({MAX_CHUNKS_PER_SESSION} chunks). "
            "Remove existing documents before uploading more."
        )

    docs = [
        Document(
            page_content=chunk,
            metadata={"session_id": session_id, "filename": filename, "chunk_index": i},
        )
        for i, chunk in enumerate(chunks)
    ]

    vs = _get_vectorstore()
    vs.add_documents(docs)
    return len(docs)


def query_session_docs(session_id: str, query: str, k: int = 3) -> str:
    """
    Retrieve top-k chunks for this session most relevant to the query.
    Returns formatted string, empty string if no docs found.
    """
    vs = _get_vectorstore()
    results = vs.similarity_search(
        query,
        k=k,
        filter={"session_id": session_id},
    )
    if not results:
        return ""
    return "\n\n---\n\n".join(doc.page_content for doc in results)


def delete_session_docs(session_id: str) -> None:
    """Remove all chunks for a session from the store."""
    _get_vectorstore().delete_where({"session_id": session_id})


def list_session_files(session_id: str) -> List[str]:
    """Return unique filenames uploaded for this session."""
    docs = _get_vectorstore().documents_where({"session_id": session_id})
    return sorted({d.metadata["filename"] for d in docs})

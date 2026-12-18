import asyncio
import io
import logging
import mimetypes
import re
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import delete, or_, select

from ratatosk.db.models import Document, DocumentChunk
from ratatosk.db.session import async_session_maker
from ratatosk.file_manager import DestPaths, FileStorageManager
from ratatosk.file_manager.cut_file.text import BOUNDARIES, decode_smart
from ratatosk.providers.embeddings import cosine_similarity, embed_texts
from ratatosk.providers.schemas import SourceItem

logger = logging.getLogger(__name__)

EmbedFn = Callable[[Sequence[str]], Awaitable[tuple[list[list[float]], str]]]
RAGSearchScope = Literal["all", "global", "private"]

DEFAULT_CHUNK_SIZE = 1200
DEFAULT_CHUNK_OVERLAP = 200
DEFAULT_MAX_CHUNKS = 500
EMBED_BATCH_SIZE = 32
DEFAULT_RAG_TOP_K = 5
DEFAULT_RAG_MIN_SCORE = 0.45
DEFAULT_RAG_MAX_CONTEXT_CHARS = 6000

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)
_MULTI_BLANK_RE = re.compile(r"\n{3,}")

_TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".mdx",
    ".rst",
    ".csv",
    ".tsv",
    ".json",
    ".jsonl",
    ".yaml",
    ".yml",
    ".toml",
    ".ini",
    ".cfg",
    ".env",
    ".xml",
    ".svg",
    ".sql",
    ".py",
    ".dart",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".java",
    ".kt",
    ".go",
    ".rs",
    ".c",
    ".h",
    ".cpp",
    ".hpp",
    ".cs",
    ".rb",
    ".php",
    ".sh",
    ".bash",
    ".zsh",
    ".dockerfile",
    ".log",
    ".dbml",
}

_BINARY_DENIED_PREFIXES = ("image/", "video/", "audio/")


class _PlainHTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript"):
            self._skip_depth += 1
        elif t in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article"):
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript"):
            self._skip_depth = max(0, self._skip_depth - 1)
        elif t in ("p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"):
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self._parts)
        lines = [ln.strip() for ln in raw.splitlines()]
        return _MULTI_BLANK_RE.sub("\n\n", "\n".join(lines)).strip()


def _extract_docx_text(raw_bytes: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            if "word/document.xml" not in zf.namelist():
                raise ValueError("Invalid DOCX archive: missing word/document.xml.")
            xml_bytes = zf.read("word/document.xml")
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid DOCX file (corrupted ZIP archive).") from exc

    root = ET.fromstring(xml_bytes)
    paragraphs: list[str] = []
    for elem in root.iter():
        if elem.tag.endswith("}p") or elem.tag == "p":
            texts = [
                t.text
                for t in elem.iter()
                if (t.tag.endswith("}t") or t.tag == "t") and t.text
            ]
            line = "".join(texts).strip()
            if line:
                paragraphs.append(line)
    return "\n\n".join(paragraphs)


def _extract_odt_text(raw_bytes: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            if "content.xml" not in zf.namelist():
                raise ValueError("Invalid ODT archive: missing content.xml.")
            xml_bytes = zf.read("content.xml")
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid ODT file (corrupted ZIP archive).") from exc

    root = ET.fromstring(xml_bytes)
    paragraphs: list[str] = []
    for elem in root.iter():
        if elem.tag.endswith(("}p", "}h")) or elem.tag in ("p", "h"):
            line = "".join(elem.itertext()).strip()
            if line:
                paragraphs.append(line)
    return "\n\n".join(paragraphs)


def _extract_pdf_text(raw_bytes: bytes) -> str:
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ValueError(
            "PDF extraction requires the optional 'pypdf' package. "
            "Upload Markdown, TXT, HTML, DOCX, or ODT, or install pypdf."
        ) from exc

    reader = PdfReader(io.BytesIO(raw_bytes))
    pages: list[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        txt = (page.extract_text() or "").strip()
        if txt:
            pages.append(f"## Page {idx}\n{txt}")
    return "\n\n".join(pages)


def extract_document_text(
    raw_bytes: bytes,
    filename: str,
    mime_type: str = "",
) -> str:
    """Extract clean UTF-8 text from supported document formats for RAG chunking."""
    if not raw_bytes:
        raise ValueError("Document file is empty.")

    ext = Path(filename or "").suffix.lower()
    mime = (mime_type or "").split(";", 1)[0].strip().lower()
    if not mime or mime == "application/octet-stream":
        guessed, _ = mimetypes.guess_type(filename or "")
        mime = (guessed or "").lower()

    if any(mime.startswith(pref) for pref in _BINARY_DENIED_PREFIXES):
        raise ValueError(f"Unsupported binary media type for RAG indexing: '{mime}'.")

    if ext == ".docx" or mime == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        text = _extract_docx_text(raw_bytes)
    elif ext == ".odt" or mime == "application/vnd.oasis.opendocument.text":
        text = _extract_odt_text(raw_bytes)
    elif ext == ".pdf" or mime == "application/pdf":
        text = _extract_pdf_text(raw_bytes)
    elif ext in (".html", ".htm", ".xhtml") or mime in ("text/html", "application/xhtml+xml"):
        parser = _PlainHTMLTextExtractor()
        parser.feed(decode_smart(raw_bytes))
        text = parser.get_text()
    elif (
        ext in _TEXT_EXTENSIONS
        or mime.startswith("text/")
        or mime in ("application/json", "application/xml", "application/yaml", "application/x-yaml", "application/toml", "application/javascript")
    ):
        text = decode_smart(raw_bytes)
    else:
        # Fallback for extensionless text files: reject if NUL bytes appear (binary)
        if b"\x00" in raw_bytes[:8192]:
            raise ValueError(
                f"Unsupported binary file format '{filename}' ({mime or 'unknown'})."
            )
        text = decode_smart(raw_bytes)

    cleaned = _MULTI_BLANK_RE.sub("\n\n", text.replace("\r\n", "\n")).strip()
    if not cleaned:
        raise ValueError(f"No extractable text content found in '{filename}'.")
    return cleaned


@dataclass(frozen=True, slots=True)
class ChunkSlice:
    index: int
    content: str
    section: str | None
    char_start: int
    char_end: int


def _active_heading_before(text: str, pos: int) -> str | None:
    last_heading: str | None = None
    for m in _HEADING_RE.finditer(text):
        if m.start() > pos:
            break
        last_heading = m.group(2).strip()[:160]
    return last_heading


def chunk_document_text(
    text: str,
    *,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_CHUNK_OVERLAP,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
) -> list[ChunkSlice]:
    """Split text into overlapping, boundary-aware chunks with Markdown heading provenance."""
    clean = _MULTI_BLANK_RE.sub("\n\n", (text or "").replace("\r\n", "\n")).strip()
    if not clean:
        return []

    size = max(100, int(chunk_size))
    ov = max(0, min(int(overlap), size - 50))
    margin = max(40, min(240, size // 5))

    slices: list[ChunkSlice] = []
    n = len(clean)
    cursor = 0

    while cursor < n and len(slices) < max_chunks:
        target_end = min(n, cursor + size)
        if target_end >= n:
            cut = n
        else:
            win_start = max(cursor + size // 2, target_end - margin)
            window = clean[win_start:target_end]
            cut = target_end
            for pat in BOUNDARIES:
                matches = list(pat.finditer(window))
                if matches:
                    cut = win_start + matches[-1].end()
                    break

        raw_piece = clean[cursor:cut]
        stripped = raw_piece.strip()
        if stripped:
            lead_ws = len(raw_piece) - len(raw_piece.lstrip())
            start_off = cursor + lead_ws
            end_off = start_off + len(stripped)
            section = _active_heading_before(clean, start_off)
            slices.append(
                ChunkSlice(
                    index=len(slices),
                    content=stripped,
                    section=section,
                    char_start=start_off,
                    char_end=end_off,
                )
            )

        if cut >= n:
            break
        next_cursor = max(cursor + 1, cut - ov)
        # Snap overlap start forward to a clean word/line boundary when possible
        if next_cursor < n and not clean[next_cursor - 1].isspace():
            ws_idx = clean.find(" ", next_cursor, min(n, next_cursor + 40))
            nl_idx = clean.find("\n", next_cursor, min(n, next_cursor + 40))
            candidates = [i for i in (ws_idx, nl_idx) if i != -1]
            if candidates:
                next_cursor = min(candidates) + 1
        cursor = next_cursor

    return slices


async def _embed_chunks_batched(
    slices: Sequence[ChunkSlice],
    *,
    filename: str,
    user_id: str | None,
    embed_fn: EmbedFn | None = None,
) -> tuple[list[list[float]], str]:
    texts_to_embed = [
        f"[{filename} — {s.section}]\n{s.content}"
        if s.section
        else f"[{filename}]\n{s.content}"
        for s in slices
    ]

    all_vectors: list[list[float]] = []
    resolved_model = ""

    for start in range(0, len(texts_to_embed), EMBED_BATCH_SIZE):
        batch = texts_to_embed[start : start + EMBED_BATCH_SIZE]
        if embed_fn is not None:
            vecs, model_name = await embed_fn(batch)
        else:
            vecs, model_name = await embed_texts(batch, user_id=user_id)
        all_vectors.extend(vecs)
        if model_name:
            resolved_model = model_name

    if len(all_vectors) != len(slices):
        raise RuntimeError(
            f"Embedding count mismatch ({len(all_vectors)} vectors for {len(slices)} chunks)."
        )
    return all_vectors, resolved_model


async def index_document_bytes(
    *,
    raw_bytes: bytes,
    filename: str,
    mime_type: str,
    owner_user_id: str | None,
    actor_user_id: str | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    embed_fn: EmbedFn | None = None,
) -> tuple[Document, int, str]:
    """Extract, chunk, embed, store on disk, and persist a RAG `Document` + `DocumentChunk`s."""
    clean_name = Path(filename or "document.txt").name or "document.txt"
    resolved_mime = (mime_type or "").split(";", 1)[0].strip().lower()
    if not resolved_mime or resolved_mime == "application/octet-stream":
        resolved_mime = mimetypes.guess_type(clean_name)[0] or "text/plain"

    extracted_text = await asyncio.to_thread(
        extract_document_text, raw_bytes, clean_name, resolved_mime
    )
    slices = chunk_document_text(
        extracted_text, chunk_size=chunk_size, overlap=chunk_overlap
    )
    if not slices:
        raise ValueError(f"Document '{clean_name}' produced no indexable text chunks.")

    vectors, emb_model = await _embed_chunks_batched(
        slices,
        filename=clean_name,
        user_id=actor_user_id or owner_user_id,
        embed_fn=embed_fn,
    )

    storage = FileStorageManager()
    _, rel_path, file_size = await asyncio.to_thread(
        storage.save_file, DestPaths.DOCUMENTS, raw_bytes
    )

    async with async_session_maker() as session:
        doc = Document(
            user_id=owner_user_id,
            filename=clean_name,
            mime_type=resolved_mime[:100],
            file_path=rel_path,
            file_size=file_size,
        )
        session.add(doc)
        await session.flush()

        chunk_rows = [
            DocumentChunk(
                document_id=doc.id,
                chunk_index=s.index,
                content=s.content,
                embedding=vec,
                chunk_metadata={
                    "filename": clean_name,
                    "section": s.section,
                    "char_start": s.char_start,
                    "char_end": s.char_end,
                    "embedding_model": emb_model,
                },
            )
            for s, vec in zip(slices, vectors)
        ]
        session.add_all(chunk_rows)
        await session.commit()
        await session.refresh(doc)

    return doc, len(chunk_rows), emb_model


async def reindex_document_by_id(
    document_id: str,
    *,
    actor_user_id: str | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    embed_fn: EmbedFn | None = None,
) -> tuple[Document, int, str]:
    """Re-extract, re-chunk, and re-embed an existing stored `Document`."""
    async with async_session_maker() as session:
        doc = await session.get(Document, document_id)
        if doc is None:
            raise LookupError("Document not found.")

    storage = FileStorageManager()
    raw_bytes = await asyncio.to_thread(storage.read_bytes, doc.file_path)
    extracted_text = await asyncio.to_thread(
        extract_document_text, raw_bytes, doc.filename, doc.mime_type
    )
    slices = chunk_document_text(
        extracted_text, chunk_size=chunk_size, overlap=chunk_overlap
    )
    if not slices:
        raise ValueError(f"Document '{doc.filename}' produced no indexable text chunks.")

    vectors, emb_model = await _embed_chunks_batched(
        slices,
        filename=doc.filename,
        user_id=actor_user_id or doc.user_id,
        embed_fn=embed_fn,
    )

    async with async_session_maker() as session:
        doc_db = await session.get(Document, document_id)
        if doc_db is None:
            raise LookupError("Document not found.")
        await session.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == doc_db.id)
        )
        chunk_rows = [
            DocumentChunk(
                document_id=doc_db.id,
                chunk_index=s.index,
                content=s.content,
                embedding=vec,
                chunk_metadata={
                    "filename": doc_db.filename,
                    "section": s.section,
                    "char_start": s.char_start,
                    "char_end": s.char_end,
                    "embedding_model": emb_model,
                },
            )
            for s, vec in zip(slices, vectors)
        ]
        session.add_all(chunk_rows)
        await session.commit()
        await session.refresh(doc_db)

    return doc_db, len(chunk_rows), emb_model


@dataclass(slots=True)
class RetrievedChunk:
    chunk_id: str
    document_id: str
    filename: str
    mime_type: str
    is_global: bool
    chunk_index: int
    content: str
    section: str | None
    score: float
    metadata: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "document_id": self.document_id,
            "filename": self.filename,
            "mime_type": self.mime_type,
            "is_global": self.is_global,
            "chunk_index": self.chunk_index,
            "content": self.content,
            "section": self.section,
            "score": round(self.score, 4),
            "metadata": dict(self.metadata),
        }


def _scope_filter(user_id: str | None, scope: RAGSearchScope):
    if scope == "global" or not user_id:
        return Document.user_id.is_(None)
    if scope == "private":
        return Document.user_id == user_id
    return or_(Document.user_id == user_id, Document.user_id.is_(None))


async def search_rag_chunks(
    user_id: str | None,
    query_text: str,
    *,
    conversation_id: str | None = None,
    top_k: int = DEFAULT_RAG_TOP_K,
    min_score: float = DEFAULT_RAG_MIN_SCORE,
    scope: RAGSearchScope = "all",
    document_ids: Sequence[str] | None = None,
    embed_fn: EmbedFn | None = None,
) -> list[RetrievedChunk]:
    """Retrieve top-K semantically similar chunks across accessible global and personal documents."""
    clean_query = (query_text or "").strip()
    if not clean_query or top_k <= 0:
        return []

    owner_cond = _scope_filter(user_id, scope)
    async with async_session_maker() as session:
        # Fast existence check avoids embedding API call when no documents exist
        exists_stmt = select(Document.id).where(owner_cond)
        if document_ids:
            exists_stmt = exists_stmt.where(Document.id.in_(list(document_ids)))
        first_doc_id = (await session.execute(exists_stmt.limit(1))).scalar_one_or_none()
        if first_doc_id is None:
            return []

        stmt = (
            select(
                DocumentChunk.id,
                DocumentChunk.document_id,
                DocumentChunk.chunk_index,
                DocumentChunk.content,
                DocumentChunk.embedding,
                DocumentChunk.chunk_metadata,
                Document.filename,
                Document.mime_type,
                Document.user_id,
            )
            .join(Document, DocumentChunk.document_id == Document.id)
            .where(owner_cond)
        )
        if document_ids:
            stmt = stmt.where(Document.id.in_(list(document_ids)))
        rows = (await session.execute(stmt)).all()

    if not rows:
        return []

    if embed_fn is not None:
        vectors, q_model = await embed_fn([clean_query[:2000]])
    else:
        vectors, q_model = await embed_texts(
            [clean_query[:2000]],
            user_id=user_id,
            conversation_id=conversation_id,
        )
    if not vectors:
        return []
    q_vec = vectors[0]
    q_len = len(q_vec)

    scored: list[tuple[float, str, int, Any]] = []
    for row in rows:
        emb = row.embedding
        if not emb or len(emb) != q_len:
            continue
        meta = row.chunk_metadata or {}
        chunk_model = meta.get("embedding_model")
        if q_model and chunk_model and chunk_model != q_model:
            continue
        sim = cosine_similarity(q_vec, emb)
        if sim >= min_score:
            scored.append((sim, row.filename.lower(), row.chunk_index, row))

    scored.sort(key=lambda item: (-item[0], item[1], item[2]))

    results: list[RetrievedChunk] = []
    for sim, _, _, row in scored[:top_k]:
        meta = dict(row.chunk_metadata or {})
        results.append(
            RetrievedChunk(
                chunk_id=row.id,
                document_id=row.document_id,
                filename=row.filename,
                mime_type=row.mime_type,
                is_global=row.user_id is None,
                chunk_index=row.chunk_index,
                content=row.content,
                section=meta.get("section"),
                score=sim,
                metadata=meta,
            )
        )
    return results


async def build_rag_context_block(
    user_id: str | None,
    query_text: str | None = None,
    *,
    conversation_id: str | None = None,
    top_k: int = DEFAULT_RAG_TOP_K,
    min_score: float = DEFAULT_RAG_MIN_SCORE,
    max_chars: int = DEFAULT_RAG_MAX_CONTEXT_CHARS,
    embed_fn: EmbedFn | None = None,
) -> tuple[str, list[SourceItem]]:
    """Build `<knowledge_base>...</knowledge_base>` and matching `SourceItem` citations for a prompt."""
    clean_query = (query_text or "").strip()
    if not clean_query:
        return "", []

    try:
        matches = await search_rag_chunks(
            user_id,
            clean_query,
            conversation_id=conversation_id,
            top_k=top_k,
            min_score=min_score,
            scope="all",
            embed_fn=embed_fn,
        )
    except Exception:  # noqa: BLE001
        logger.debug("RAG knowledge base lookup skipped due to error", exc_info=True)
        return "", []

    if not matches:
        return "", []

    lines: list[str] = [
        "<knowledge_base>",
        "Retrieved excerpts from the user's and deployment's knowledge base. "
        "Use them when relevant to answer accurately and cite the document filename:",
    ]
    sources: list[SourceItem] = []
    used_chars = 0

    for m in matches:
        piece = m.content.strip()
        if not piece:
            continue
        if used_chars > 0 and (used_chars + len(piece)) > max_chars:
            break
        used_chars += len(piece)

        scope_tag = "global" if m.is_global else "private"
        sec_attr = (
            f' section="{m.section.replace(chr(34), chr(39))}"'
            if m.section
            else ""
        )
        lines.append(
            f'<excerpt document="{m.filename}" scope="{scope_tag}"'
            f'{sec_attr} chunk="{m.chunk_index}" score="{m.score:.2f}">'
        )
        lines.append(piece)
        lines.append("</excerpt>")

        title = f"{m.filename} — {m.section}" if m.section else m.filename
        sources.append(
            SourceItem(
                kind="document",
                title=title,
                document_id=m.document_id,
                chunk_index=m.chunk_index,
                score=round(m.score, 4),
                mime_type=m.mime_type,
            )
        )

    lines.append("</knowledge_base>")
    if not sources:
        return "", []
    return "\n".join(lines), sources

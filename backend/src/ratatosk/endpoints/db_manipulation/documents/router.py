import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select

from ratatosk.core.policies import enforce_daily_quotas, resolve_user_policy
from ratatosk.core.security import get_current_user
from ratatosk.db.models import Document, DocumentChunk, User
from ratatosk.db.session import async_session_maker
from ratatosk.file_manager import FileStorageManager
from ratatosk.providers.rag import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    DEFAULT_RAG_MIN_SCORE,
    DEFAULT_RAG_TOP_K,
    RAGSearchScope,
    index_document_bytes,
    reindex_document_by_id,
    search_rag_chunks,
)

router = APIRouter(prefix="/documents", tags=["Knowledge Base (RAG)"])


class DocumentTextIngestRequest(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)
    content: str = Field(..., min_length=1)
    mime_type: str = Field(default="text/markdown", max_length=100)
    is_global: bool = False
    chunk_size: int = Field(default=DEFAULT_CHUNK_SIZE, ge=100, le=8000)
    chunk_overlap: int = Field(default=DEFAULT_CHUNK_OVERLAP, ge=0, le=2000)


class DocumentSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=DEFAULT_RAG_TOP_K, ge=1, le=25)
    min_score: float = Field(default=DEFAULT_RAG_MIN_SCORE, ge=0.0, le=1.0)
    scope: RAGSearchScope = "all"
    document_ids: list[str] | None = None


class DocumentChunkData(BaseModel):
    id: str
    chunk_index: int
    content: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class DocumentData(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    user_id: str | None = None
    is_global: bool
    filename: str
    mime_type: str
    file_size: int
    chunk_count: int = 0
    embedding_model: str | None = None
    created_at: AwareDatetime


class DocumentDetailData(DocumentData):
    chunks: list[DocumentChunkData] | None = None


def _to_doc_data(
    doc: Document,
    *,
    chunk_count: int = 0,
    embedding_model: str | None = None,
) -> DocumentData:
    return DocumentData(
        id=doc.id,
        user_id=doc.user_id,
        is_global=doc.user_id is None,
        filename=doc.filename,
        mime_type=doc.mime_type,
        file_size=doc.file_size,
        chunk_count=chunk_count,
        embedding_model=embedding_model,
        created_at=doc.created_at,
    )


async def _enforce_doc_write_policy(user: User, *, is_global: bool) -> None:
    if is_global and not user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Only administrators can manage shared global documents.",
        )
    policy = await resolve_user_policy(user)
    if not policy.get("capabilities.upload_documents"):
        raise HTTPException(
            status_code=403,
            detail="Document uploads are disabled by your access policy.",
        )
    await enforce_daily_quotas(policy)


@router.post("/upload")
async def upload_document(
    user: Annotated[User, Depends(get_current_user)],
    file: UploadFile = File(...),
    is_global: bool = Form(default=False),
    chunk_size: int = Form(default=DEFAULT_CHUNK_SIZE),
    chunk_overlap: int = Form(default=DEFAULT_CHUNK_OVERLAP),
) -> DocumentData:
    """Upload, extract, chunk, and vectorize a knowledge-base document (shared or private)."""
    try:
        await _enforce_doc_write_policy(user, is_global=is_global)
        raw_bytes = await file.read()
    finally:
        await file.close()

    try:
        doc, chunk_count, emb_model = await index_document_bytes(
            raw_bytes=raw_bytes,
            filename=file.filename or "document.txt",
            mime_type=file.content_type or "",
            owner_user_id=None if is_global else user.id,
            actor_user_id=user.id,
            chunk_size=max(100, min(chunk_size, 8000)),
            chunk_overlap=max(0, min(chunk_overlap, 2000)),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return _to_doc_data(doc, chunk_count=chunk_count, embedding_model=emb_model)


@router.post("/text")
async def ingest_text_document(
    data: DocumentTextIngestRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> DocumentData:
    """Ingest raw text or Markdown directly into the RAG knowledge base."""
    await _enforce_doc_write_policy(user, is_global=data.is_global)
    try:
        doc, chunk_count, emb_model = await index_document_bytes(
            raw_bytes=data.content.encode("utf-8"),
            filename=data.filename,
            mime_type=data.mime_type,
            owner_user_id=None if data.is_global else user.id,
            actor_user_id=user.id,
            chunk_size=data.chunk_size,
            chunk_overlap=data.chunk_overlap,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return _to_doc_data(doc, chunk_count=chunk_count, embedding_model=emb_model)


@router.get("/list")
async def list_documents(
    user: Annotated[User, Depends(get_current_user)],
    include_global: bool = True,
    all_users: bool = False,
    user_id: str | None = None,
) -> list[DocumentData]:
    async with async_session_maker() as session:
        stmt = select(Document)
        if all_users:
            if not user.is_admin:
                raise HTTPException(
                    status_code=403, detail="Administrator privileges required."
                )
        else:
            target_uid = user.id
            if user_id and user_id != user.id:
                if not user.is_admin:
                    raise HTTPException(
                        status_code=403, detail="Not enough permissions."
                    )
                target_uid = user_id

            if include_global:
                stmt = stmt.where(
                    or_(Document.user_id == target_uid, Document.user_id.is_(None))
                )
            else:
                stmt = stmt.where(Document.user_id == target_uid)

        stmt = stmt.order_by(
            Document.user_id.is_not(None).asc(), Document.created_at.desc()
        )
        docs = list((await session.execute(stmt)).scalars().all())
        if not docs:
            return []

        doc_ids = [d.id for d in docs]
        counts_rows = (
            await session.execute(
                select(DocumentChunk.document_id, func.count(DocumentChunk.id))
                .where(DocumentChunk.document_id.in_(doc_ids))
                .group_by(DocumentChunk.document_id)
            )
        ).all()
        counts_map = {str(did): int(cnt) for did, cnt in counts_rows}

    return [_to_doc_data(d, chunk_count=counts_map.get(d.id, 0)) for d in docs]


@router.get("")
async def get_document(
    document_id: str,
    user: Annotated[User, Depends(get_current_user)],
    include_chunks: bool = False,
) -> DocumentDetailData:
    async with async_session_maker() as session:
        doc = await session.get(Document, document_id)
        if doc is None:
            raise HTTPException(status_code=404, detail="Document not found.")
        if doc.user_id is not None and doc.user_id != user.id and not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions.")

        chunks_rows = list(
            (
                await session.execute(
                    select(DocumentChunk)
                    .where(DocumentChunk.document_id == doc.id)
                    .order_by(DocumentChunk.chunk_index.asc())
                )
            )
            .scalars()
            .all()
        )

    emb_model: str | None = None
    if chunks_rows:
        first_meta = chunks_rows[0].chunk_metadata or {}
        if isinstance(first_meta.get("embedding_model"), str):
            emb_model = first_meta["embedding_model"]

    chunks_out = (
        [
            DocumentChunkData(
                id=c.id,
                chunk_index=c.chunk_index,
                content=c.content,
                metadata=dict(c.chunk_metadata or {}),
            )
            for c in chunks_rows
        ]
        if include_chunks
        else None
    )

    return DocumentDetailData(
        id=doc.id,
        user_id=doc.user_id,
        is_global=doc.user_id is None,
        filename=doc.filename,
        mime_type=doc.mime_type,
        file_size=doc.file_size,
        chunk_count=len(chunks_rows),
        embedding_model=emb_model,
        created_at=doc.created_at,
        chunks=chunks_out,
    )


@router.get("/download")
async def download_document(
    document_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> Response:
    async with async_session_maker() as session:
        doc = await session.get(Document, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    if doc.user_id is not None and doc.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not enough permissions.")

    storage = FileStorageManager()
    try:
        raw_bytes = await asyncio.to_thread(storage.read_bytes, doc.file_path)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=404, detail="Stored document file not found on disk."
        ) from exc

    safe_name = doc.filename.replace('"', "_")
    return Response(
        content=raw_bytes,
        media_type=doc.mime_type or "application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'},
    )


@router.post("/search")
async def search_documents(
    data: DocumentSearchRequest,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, Any]:
    """Perform semantic vector search over accessible global & personal documents."""
    policy = await resolve_user_policy(user)
    if not policy.get("capabilities.use_rag"):
        raise HTTPException(
            status_code=403,
            detail="Knowledge base (RAG) search is disabled by your access policy.",
        )

    try:
        matches = await search_rag_chunks(
            user.id,
            data.query,
            top_k=data.top_k,
            min_score=data.min_score,
            scope=data.scope,
            document_ids=data.document_ids,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return {
        "query": data.query,
        "scope": data.scope,
        "count": len(matches),
        "results": [m.to_dict() for m in matches],
    }


@router.post("/reindex")
async def reindex_document(
    document_id: str,
    user: Annotated[User, Depends(get_current_user)],
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> DocumentData:
    async with async_session_maker() as session:
        doc = await session.get(Document, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")

    if doc.user_id is None and not user.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Only administrators can reindex global documents.",
        )
    if doc.user_id is not None and doc.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Not enough permissions.")

    await _enforce_doc_write_policy(user, is_global=doc.user_id is None)

    try:
        updated_doc, chunk_count, emb_model = await reindex_document_by_id(
            document_id,
            actor_user_id=user.id,
            chunk_size=max(100, min(chunk_size, 8000)),
            chunk_overlap=max(0, min(chunk_overlap, 2000)),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return _to_doc_data(updated_doc, chunk_count=chunk_count, embedding_model=emb_model)


@router.delete("")
async def delete_document(
    document_id: str,
    user: Annotated[User, Depends(get_current_user)],
) -> dict[str, str]:
    async with async_session_maker() as session:
        doc = await session.get(Document, document_id)
        if doc is None:
            raise HTTPException(status_code=404, detail="Document not found.")
        if doc.user_id is None and not user.is_admin:
            raise HTTPException(
                status_code=403,
                detail="Only administrators can delete global documents.",
            )
        if doc.user_id is not None and doc.user_id != user.id and not user.is_admin:
            raise HTTPException(status_code=403, detail="Not enough permissions.")

        stored_path = doc.file_path
        await session.delete(doc)
        await session.flush()

        remaining_refs = int(
            (
                await session.execute(
                    select(func.count(Document.id)).where(
                        Document.file_path == stored_path
                    )
                )
            ).scalar()
            or 0
        )
        await session.commit()

    if remaining_refs == 0 and stored_path:
        storage = FileStorageManager()
        await asyncio.to_thread(storage.delete_file, stored_path)

    return {"status": "deleted", "id": document_id}

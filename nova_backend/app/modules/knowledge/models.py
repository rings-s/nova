"""knowledge · PERSISTENCE layer — knowledge_documents and knowledge_chunks.

Both tenant-owned under forced RLS (migration `b7c8d9e0f1a2`). The vectors are
pgvector columns in Postgres itself: one database, one RLS policy, one backup.

Layer rule: sqlalchemy and `app.db` only. No fastapi, no service.
"""

import uuid

from pgvector.sqlalchemy import Vector
from sqlalchemy import Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.mixins import TenantOwnedMixin, TimestampMixin, UUIDPKMixin
from app.db.types import EnumValue
from app.integrations.embeddings import EMBEDDING_DIMENSIONS
from app.modules.knowledge.domain import KnowledgeAudience, KnowledgeSourceKind


class KnowledgeDocument(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """The FAQ and policies an owner writes for the assistant: one per business."""

    __tablename__ = "knowledge_documents"
    __table_args__ = (UniqueConstraint("tenant_id", "business_id"),)

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class KnowledgeChunk(Base, UUIDPKMixin, TimestampMixin, TenantOwnedMixin):
    """One searchable piece of a record's text, with its vector."""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        UniqueConstraint("tenant_id", "source_kind", "source_id", "chunk_index"),
        Index("ix_knowledge_chunks_tenant_business", "tenant_id", "business_id", "audience"),
        # Nearest-neighbour search by cosine distance (`<=>`), as `nearest` orders.
        Index(
            "ix_knowledge_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    business_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_kind: Mapped[KnowledgeSourceKind] = mapped_column(
        EnumValue(KnowledgeSourceKind, length=32), nullable=False
    )
    #: The record the text came from: a service, a review, the business, the document.
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    audience: Mapped[KnowledgeAudience] = mapped_column(
        EnumValue(KnowledgeAudience, length=16), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    #: What the chunk is about, as a reader would name it ("Classic Manicure").
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    #: Of `content`: an unchanged chunk is not embedded again.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS), nullable=False)

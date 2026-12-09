"""knowledge · DELIVERY layer — DI providers and the factory outside DI."""

from typing import Annotated
from uuid import UUID

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import get_db_session, get_tenant_context
from app.integrations.embeddings import Embedder, build_embedder
from app.modules.catalog.dependencies import build_catalog_service
from app.modules.catalog.service import CatalogService
from app.modules.knowledge.repository import (
    KnowledgeChunkRepository,
    KnowledgeDocumentRepository,
)
from app.modules.knowledge.service import KnowledgeService
from app.modules.review.dependencies import build_review_service


def build_knowledge_service(
    session: AsyncSession,
    tenant_id: UUID,
    *,
    catalog: CatalogService | None = None,
    embedder: Embedder | None = None,
) -> KnowledgeService:
    """Assembles the service outside the request DI graph (agents, the worker)."""
    catalog = catalog or build_catalog_service(session, tenant_id)
    return KnowledgeService(
        chunks=KnowledgeChunkRepository(session, tenant_id),
        documents=KnowledgeDocumentRepository(session, tenant_id),
        embedder=embedder or build_embedder(),
        catalog=catalog,
        reviews=build_review_service(session, tenant_id, catalog=catalog),
        tenant_id=tenant_id,
        max_distance=get_settings().knowledge_max_distance,
        relative_margin=get_settings().knowledge_relative_margin,
    )


def get_knowledge_service(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    tenant_id: Annotated[UUID, Depends(get_tenant_context)],
) -> KnowledgeService:
    return build_knowledge_service(session, tenant_id)

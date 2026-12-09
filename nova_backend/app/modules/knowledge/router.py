"""knowledge · DELIVERY layer — HTTP.

Layer rule: schemas, service, dependencies. No business rules here.

The FAQ is part of what the business tells customers, so editing it needs
`manage_catalog`, like the rest of the storefront. Search is for staff to see
what the assistant would find; customers reach the index only through an agent.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_db_session
from app.core.security import Principal, get_principal
from app.core.throttling import write_rate_limit
from app.modules.identity.dependencies import RequirePermission
from app.modules.identity.domain import StaffPermission
from app.modules.knowledge.dependencies import get_knowledge_service
from app.modules.knowledge.domain import KnowledgeAudience
from app.modules.knowledge.schemas import (
    KnowledgeDocumentIn,
    KnowledgeDocumentOut,
    KnowledgeHitOut,
    KnowledgeReindexOut,
)
from app.modules.knowledge.service import KnowledgeService

router = APIRouter(
    prefix="/tenants/{tenant_id}/knowledge/businesses/{business_id}",
    tags=["knowledge"],
    dependencies=[Depends(RequirePermission(StaffPermission.MANAGE_CATALOG))],
)


@router.get("/document", response_model=KnowledgeDocumentOut)
async def get_knowledge_document(
    tenant_id: UUID,
    business_id: UUID,
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> KnowledgeDocumentOut:
    """The business's FAQ for its assistant: what the records cannot say
    (parking, products, prayer times, what to bring). Empty until written."""
    document = await service.get_document(business_id)
    if document is None:
        return KnowledgeDocumentOut(business_id=business_id, body="")
    return KnowledgeDocumentOut(
        business_id=business_id, body=document.body, updated_at=document.updated_at
    )


@router.put(
    "/document",
    response_model=KnowledgeDocumentOut,
    dependencies=[Depends(write_rate_limit)],
)
async def save_knowledge_document(
    tenant_id: UUID,
    business_id: UUID,
    body: KnowledgeDocumentIn,
    principal: Annotated[Principal, Depends(get_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> KnowledgeDocumentOut:
    """Replace the FAQ. It is indexed at once when the embedding model answers,
    otherwise within minutes by the worker. Prices and hours belong in the
    catalog, which the assistant reads exactly; this is for everything else."""
    document = await service.save_document(business_id, body.body, principal)
    await session.commit()
    return KnowledgeDocumentOut(
        business_id=business_id, body=document.body, updated_at=document.updated_at
    )


@router.get("/search", response_model=list[KnowledgeHitOut])
async def search_knowledge(
    tenant_id: UUID,
    business_id: UUID,
    q: Annotated[str, Query(min_length=1, max_length=500)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> list[KnowledgeHitOut]:
    """What the assistant would find for a question, closest first, staff text
    included. For checking the FAQ answers what customers ask."""
    hits = await service.search(business_id, q, reader=KnowledgeAudience.STAFF)
    return [
        KnowledgeHitOut(
            kind=str(hit.kind),
            source_id=hit.source_id,
            title=hit.title,
            content=hit.content,
            distance=round(hit.distance, 4),
        )
        for hit in hits
    ]


@router.post(
    "/reindex",
    response_model=KnowledgeReindexOut,
    dependencies=[Depends(write_rate_limit)],
)
async def reindex_knowledge(
    tenant_id: UUID,
    business_id: UUID,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    service: Annotated[KnowledgeService, Depends(get_knowledge_service)],
) -> KnowledgeReindexOut:
    """Index the business's text now rather than at the next sweep."""
    embedded = await service.reindex_business(business_id)
    await session.commit()
    return KnowledgeReindexOut(embedded_sources=embedded)

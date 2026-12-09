"""knowledge · DELIVERY layer — request and response shapes."""

from datetime import datetime
from uuid import UUID

from pydantic import Field

from app.core.schemas import ApiSchema
from app.modules.knowledge.domain import MAX_DOCUMENT_CHARS


class KnowledgeDocumentIn(ApiSchema):
    #: Questions and answers, one paragraph each: "Parking: free, behind the building."
    body: str = Field(max_length=MAX_DOCUMENT_CHARS + 1000)


class KnowledgeDocumentOut(ApiSchema):
    business_id: UUID
    body: str
    updated_at: datetime | None = None


class KnowledgeHitOut(ApiSchema):
    kind: str
    source_id: UUID
    title: str
    content: str
    distance: float


class KnowledgeReindexOut(ApiSchema):
    embedded_sources: int

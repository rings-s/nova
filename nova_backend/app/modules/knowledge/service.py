"""knowledge · APPLICATION layer — indexing records' text, and searching it.

Layer rule: domain, repository, models, events. No fastapi.
Services flush, never commit — the caller owns the transaction boundary.

What is indexed is read through the owning modules' services (catalog for
descriptions, review for comments) and this module's own FAQ document, so a
deleted service or review disappears from the index at the next sweep.
"""

import logging
from uuid import UUID

from app.core.exceptions import DomainError
from app.core.security import Principal
from app.integrations.embeddings import Embedder
from app.modules.catalog.service import CatalogService
from app.modules.knowledge.domain import (
    MAX_HITS,
    KnowledgeAudience,
    KnowledgeHit,
    KnowledgeSourceKind,
    SourceText,
    chunk_text,
    readable_by,
    validate_document,
)
from app.modules.knowledge.models import KnowledgeDocument
from app.modules.knowledge.repository import (
    KnowledgeChunkRepository,
    KnowledgeDocumentRepository,
)
from app.modules.review.service import ReviewService

logger = logging.getLogger(__name__)

#: Review comments indexed per business: the most recent.
MAX_REVIEWS_INDEXED = 200


def _bilingual(name_en: str | None, name_ar: str | None, en: str | None, ar: str | None) -> str:
    """Both languages in one text: the model is multilingual, and a customer
    asks in either."""
    parts = []
    if en and en.strip():
        parts.append(f"{name_en}: {en.strip()}" if name_en else en.strip())
    if ar and ar.strip():
        parts.append(f"{name_ar}: {ar.strip()}" if name_ar else ar.strip())
    return "\n\n".join(parts)


class KnowledgeService:
    def __init__(
        self,
        *,
        chunks: KnowledgeChunkRepository,
        documents: KnowledgeDocumentRepository,
        embedder: Embedder,
        catalog: CatalogService,
        reviews: ReviewService,
        tenant_id: UUID,
        max_distance: float,
        relative_margin: float,
    ) -> None:
        self.chunks = chunks
        self.documents = documents
        self.embedder = embedder
        self.catalog = catalog
        self.reviews = reviews
        self.tenant_id = tenant_id
        self.max_distance = max_distance
        self.relative_margin = relative_margin

    # --- the owner's FAQ document ------------------------------------------

    async def get_document(self, business_id: UUID) -> KnowledgeDocument | None:
        await self.catalog.get_business(business_id)
        return await self.documents.for_business(business_id)

    async def save_document(
        self, business_id: UUID, body: str, principal: Principal
    ) -> KnowledgeDocument:
        """Saves the FAQ and indexes it now, when the embedding model answers.

        When it does not, the text is still saved: the next sweep indexes it."""
        await self.catalog.get_business(business_id)
        text = validate_document(body)
        document = await self.documents.for_business(business_id)
        if document is None:
            document = KnowledgeDocument(
                tenant_id=self.tenant_id, business_id=business_id, body=text
            )
            self.documents.session.add(document)
        else:
            document.body = text
        document.updated_by = principal.subject_id
        await self.documents.session.flush()
        try:
            await self._index(self._document_source(document))
        except DomainError as exc:
            logger.warning("knowledge_index_deferred", extra={"error": exc.code})
        return document

    # --- search -------------------------------------------------------------

    async def search(
        self, business_id: UUID, query: str, *, reader: KnowledgeAudience
    ) -> list[KnowledgeHit]:
        """The chunks of this business closest to the question, that this reader
        may see. Empty when nothing is close enough: then the records do not say."""
        question = " ".join(query.split())[:500]
        if not question:
            return []
        [vector] = await self.embedder.embed_queries([question])
        return await self.chunks.nearest(
            business_id=business_id,
            vector=vector,
            audiences=readable_by(reader),
            limit=MAX_HITS,
            max_distance=self.max_distance,
            relative_margin=self.relative_margin,
        )

    # --- indexing -----------------------------------------------------------

    async def reindex_business(self, business_id: UUID) -> int:
        """Brings the index in line with the records: new and changed text is
        embedded, unchanged text is left, text whose record is gone is removed.
        Returns how many sources were embedded."""
        sources = await self.sources_for(business_id)
        embedded = 0
        for source in sources:
            if await self._index(source):
                embedded += 1
        present = {(s.kind, s.source_id) for s in sources}
        for kind, source_id in await self.chunks.sources_of(business_id) - present:
            await self.chunks.remove_source(kind, source_id)
        await self.chunks.session.flush()
        return embedded

    async def reindex_tenant(self) -> int:
        embedded = 0
        for business in await self.catalog.list_businesses(limit=50):
            embedded += await self.reindex_business(business.id)
        return embedded

    async def sources_for(self, business_id: UUID) -> list[SourceText]:
        """Every record of this business whose text belongs in the index."""
        business = await self.catalog.get_business(business_id)
        sources: list[SourceText] = []
        about = _bilingual(None, None, business.description_en, business.description_ar)
        if about:
            sources.append(
                SourceText(
                    kind=KnowledgeSourceKind.BUSINESS_DESCRIPTION,
                    source_id=business.id,
                    business_id=business.id,
                    title=business.name_en,
                    text=about,
                )
            )
        for location in await self.catalog.list_locations(business_id):
            for service in await self.catalog.list_services(location.id):
                text = _bilingual(
                    service.name_en, service.name_ar, service.description_en, service.description_ar
                )
                if service.is_active and text:
                    sources.append(
                        SourceText(
                            kind=KnowledgeSourceKind.SERVICE_DESCRIPTION,
                            source_id=service.id,
                            business_id=business.id,
                            title=service.name_en,
                            text=text,
                        )
                    )
        for review in await self.reviews.list_for_business(business_id, limit=MAX_REVIEWS_INDEXED):
            comment = (review.comment or "").strip()
            if comment:
                sources.append(
                    SourceText(
                        kind=KnowledgeSourceKind.REVIEW,
                        source_id=review.id,
                        business_id=business.id,
                        title=f"Review, {review.rating} out of 5",
                        text=comment,
                    )
                )
        document = await self.documents.for_business(business_id)
        if document is not None and document.body.strip():
            sources.append(self._document_source(document))
        return sources

    def _document_source(self, document: KnowledgeDocument) -> SourceText:
        return SourceText(
            kind=KnowledgeSourceKind.FAQ,
            source_id=document.id,
            business_id=document.business_id,
            title="FAQ",
            text=document.body,
        )

    async def _index(self, source: SourceText) -> bool:
        """Embeds a source's chunks when its text changed. True when it did."""
        chunks = chunk_text(source.text)
        current = [(c.index, c.content_hash) for c in chunks]
        if current == await self.chunks.hashes_for(source.kind, source.source_id):
            return False
        if not chunks:
            await self.chunks.remove_source(source.kind, source.source_id)
            return True
        vectors = await self.embedder.embed_passages(
            [f"{source.title}\n{chunk.content}" for chunk in chunks]
        )
        await self.chunks.replace_source(
            kind=source.kind,
            source_id=source.source_id,
            business_id=source.business_id,
            audience=source.audience,
            title=source.title,
            chunks=[
                (chunk.index, chunk.content, chunk.content_hash, vector)
                for chunk, vector in zip(chunks, vectors, strict=True)
            ],
        )
        return True

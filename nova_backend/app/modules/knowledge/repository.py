"""knowledge · PERSISTENCE layer — documents, chunks and the vector search.

Layer rule: models and `app.db` only. No fastapi, no service.
"""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import delete, select

from app.db.repository import TenantScopedRepository
from app.modules.knowledge.domain import (
    KnowledgeAudience,
    KnowledgeHit,
    KnowledgeSourceKind,
)
from app.modules.knowledge.models import KnowledgeChunk, KnowledgeDocument


class KnowledgeDocumentRepository(TenantScopedRepository[KnowledgeDocument]):
    model = KnowledgeDocument

    async def for_business(self, business_id: UUID) -> KnowledgeDocument | None:
        stmt = self._scope(
            select(KnowledgeDocument).where(KnowledgeDocument.business_id == business_id)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()


class KnowledgeChunkRepository(TenantScopedRepository[KnowledgeChunk]):
    model = KnowledgeChunk

    async def hashes_for(self, kind: KnowledgeSourceKind, source_id: UUID) -> list[tuple[int, str]]:
        stmt = self._scope(
            select(KnowledgeChunk.chunk_index, KnowledgeChunk.content_hash)
            .where(KnowledgeChunk.source_kind == kind, KnowledgeChunk.source_id == source_id)
            .order_by(KnowledgeChunk.chunk_index)
        )
        return [(row[0], row[1]) for row in (await self.session.execute(stmt)).all()]

    async def replace_source(
        self,
        *,
        kind: KnowledgeSourceKind,
        source_id: UUID,
        business_id: UUID,
        audience: KnowledgeAudience,
        title: str,
        chunks: Sequence[tuple[int, str, str, list[float]]],
    ) -> None:
        """A record's chunks, all of them, in place of what was there."""
        await self.remove_source(kind, source_id)
        for index, content, digest, vector in chunks:
            self.session.add(
                KnowledgeChunk(
                    tenant_id=self.tenant_id,
                    business_id=business_id,
                    source_kind=kind,
                    source_id=source_id,
                    audience=audience,
                    chunk_index=index,
                    title=title[:200],
                    content=content,
                    content_hash=digest,
                    embedding=vector,
                )
            )
        await self.session.flush()

    async def remove_source(self, kind: KnowledgeSourceKind, source_id: UUID) -> None:
        await self.session.execute(
            delete(KnowledgeChunk).where(
                KnowledgeChunk.tenant_id == self.tenant_id,
                KnowledgeChunk.source_kind == kind,
                KnowledgeChunk.source_id == source_id,
            )
        )

    async def sources_of(self, business_id: UUID) -> set[tuple[KnowledgeSourceKind, UUID]]:
        stmt = self._scope(
            select(KnowledgeChunk.source_kind, KnowledgeChunk.source_id)
            .where(KnowledgeChunk.business_id == business_id)
            .distinct()
        )
        return {(KnowledgeSourceKind(r[0]), r[1]) for r in (await self.session.execute(stmt))}

    async def nearest(
        self,
        *,
        business_id: UUID,
        vector: list[float],
        audiences: frozenset[KnowledgeAudience],
        limit: int,
        max_distance: float,
        relative_margin: float,
    ) -> list[KnowledgeHit]:
        """The closest chunks of one business that this reader may see, each
        within `max_distance` and within `relative_margin` of the best one."""
        distance = KnowledgeChunk.embedding.cosine_distance(vector).label("distance")
        stmt = self._scope(
            select(KnowledgeChunk, distance)
            .where(
                KnowledgeChunk.business_id == business_id,
                KnowledgeChunk.audience.in_(sorted(audiences)),
            )
            .order_by(distance)
            .limit(limit)
        )
        hits: list[KnowledgeHit] = []
        cutoff = max_distance
        for chunk, dist in (await self.session.execute(stmt)).all():
            if not hits:
                cutoff = min(max_distance, float(dist) + relative_margin)
            if float(dist) > cutoff:
                break
            hits.append(
                KnowledgeHit(
                    kind=KnowledgeSourceKind(chunk.source_kind),
                    source_id=chunk.source_id,
                    title=chunk.title,
                    content=chunk.content,
                    distance=float(dist),
                )
            )
        return hits

"""knowledge · tenant isolation and the vector search. Needs Postgres with pgvector.

Read as the schema owner, which RLS does not restrict, so only the
repository's own filter can pass them (see tests/modules/catalog/test_repository.py).
"""

from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.knowledge.domain import KnowledgeAudience, KnowledgeSourceKind, readable_by
from app.modules.knowledge.repository import KnowledgeChunkRepository
from tests.modules.knowledge.fakes import _vector


async def _index(repo: KnowledgeChunkRepository, business_id, kind, text, *, audience):
    await repo.replace_source(
        kind=kind,
        source_id=uuid4(),
        business_id=business_id,
        audience=audience,
        title=kind.value,
        chunks=[(0, text, "hash", _vector(text))],
    )


async def test_another_tenants_chunks_are_never_found(
    db_session: AsyncSession, tenant_factory, as_owner
) -> None:
    tenant_a, tenant_b = await tenant_factory(), await tenant_factory()
    business_id = uuid4()
    async with as_owner():
        await _index(
            KnowledgeChunkRepository(db_session, tenant_a.id),
            business_id,
            KnowledgeSourceKind.FAQ,
            "Parking is free behind the building",
            audience=KnowledgeAudience.PUBLIC,
        )
        for tenant, expected in ((tenant_b, 0), (tenant_a, 1)):
            hits = await KnowledgeChunkRepository(db_session, tenant.id).nearest(
                business_id=business_id,
                vector=_vector("parking"),
                audiences=readable_by(KnowledgeAudience.STAFF),
                limit=4,
                max_distance=2.0,
                relative_margin=2.0,
            )
            assert len(hits) == expected


async def test_a_customer_never_finds_staff_text(
    db_session: AsyncSession, tenant_factory, as_owner
) -> None:
    tenant = await tenant_factory()
    business_id = uuid4()
    repo = KnowledgeChunkRepository(db_session, tenant.id)
    async with as_owner():
        await _index(
            repo,
            business_id,
            KnowledgeSourceKind.REVIEW,
            "The parking was full and I was late",
            audience=KnowledgeAudience.STAFF,
        )
        await _index(
            repo,
            business_id,
            KnowledgeSourceKind.FAQ,
            "Parking is free behind the building",
            audience=KnowledgeAudience.PUBLIC,
        )

        def search(reader):
            return repo.nearest(
                business_id=business_id,
                vector=_vector("parking"),
                audiences=readable_by(reader),
                limit=4,
                max_distance=2.0,
                relative_margin=2.0,
            )

        assert {h.kind for h in await search(KnowledgeAudience.PUBLIC)} == {KnowledgeSourceKind.FAQ}
        assert {h.kind for h in await search(KnowledgeAudience.STAFF)} == {
            KnowledgeSourceKind.FAQ,
            KnowledgeSourceKind.REVIEW,
        }


async def test_nothing_close_enough_is_nothing(
    db_session: AsyncSession, tenant_factory, as_owner
) -> None:
    tenant = await tenant_factory()
    business_id = uuid4()
    repo = KnowledgeChunkRepository(db_session, tenant.id)
    async with as_owner():
        await _index(
            repo,
            business_id,
            KnowledgeSourceKind.FAQ,
            "Parking is free behind the building",
            audience=KnowledgeAudience.PUBLIC,
        )
        hits = await repo.nearest(
            business_id=business_id,
            vector=_vector("manicure gel polish colours"),
            audiences=readable_by(KnowledgeAudience.PUBLIC),
            limit=4,
            max_distance=0.5,
            relative_margin=0.05,
        )
        assert hits == []

"""knowledge over HTTP: the FAQ, the search staff use to check it, reindexing.
Needs Postgres with pgvector. The embedding model is `fakes.WordEmbedder`."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import Principal, PrincipalKind, get_principal
from app.db.session import set_tenant_scope
from app.integrations.embeddings import NotConfiguredEmbedder
from app.modules.knowledge import dependencies as knowledge_dependencies
from app.modules.knowledge.dependencies import build_knowledge_service
from app.modules.knowledge.domain import KnowledgeAudience, KnowledgeSourceKind
from tests.modules.knowledge.fakes import WordEmbedder

FAQ = (
    "Parking: free parking behind the building, enter from King Fahd Road.\n\n"
    "What should I bring? Nothing, we provide towels and gowns.\n\n"
    "المواقف: مواقف مجانية خلف المبنى."
)


@pytest.fixture
def embedder(monkeypatch) -> WordEmbedder:
    fake = WordEmbedder()
    monkeypatch.setattr(knowledge_dependencies, "build_embedder", lambda: fake)
    return fake


async def test_the_owner_writes_the_faq_and_the_search_finds_it(
    client: AsyncClient, tenant_factory, business_factory, embedder
):
    tenant = await tenant_factory()
    business = await business_factory(tenant)
    base = f"/api/v1/tenants/{tenant.id}/knowledge/businesses/{business.id}"

    empty = await client.get(f"{base}/document")
    assert empty.status_code == 200, empty.text
    assert empty.json()["body"] == ""

    saved = await client.put(f"{base}/document", json={"body": FAQ})
    assert saved.status_code == 200, saved.text
    assert (await client.get(f"{base}/document")).json()["body"] == FAQ

    found = await client.get(f"{base}/search", params={"q": "Is there parking?"})
    assert found.status_code == 200, found.text
    [hit, *_] = found.json()
    assert hit["kind"] == "faq"
    assert "behind the building" in hit["content"]


async def test_a_faq_is_saved_when_the_embedding_model_is_down(
    client: AsyncClient, tenant_factory, business_factory, monkeypatch
):
    monkeypatch.setattr(knowledge_dependencies, "build_embedder", NotConfiguredEmbedder)
    tenant = await tenant_factory()
    business = await business_factory(tenant)
    base = f"/api/v1/tenants/{tenant.id}/knowledge/businesses/{business.id}"

    saved = await client.put(f"{base}/document", json={"body": FAQ})

    assert saved.status_code == 200, saved.text
    # Searching needs the model: an honest 503, not a 500.
    down = await client.get(f"{base}/search", params={"q": "parking"})
    assert down.status_code == 503
    assert down.json()["error"]["code"] == "integration_not_configured"


async def test_a_customer_cannot_read_or_edit_the_faq(
    app: FastAPI, client: AsyncClient, tenant_factory, business_factory, embedder
):
    tenant = await tenant_factory()
    business = await business_factory(tenant)
    app.dependency_overrides[get_principal] = lambda: Principal(
        subject_id=uuid4(), kind=PrincipalKind.CUSTOMER
    )
    base = f"/api/v1/tenants/{tenant.id}/knowledge/businesses/{business.id}"

    assert (await client.get(f"{base}/document")).status_code == 403
    assert (await client.put(f"{base}/document", json={"body": FAQ})).status_code == 403
    assert (await client.get(f"{base}/search", params={"q": "x"})).status_code == 403


async def test_reindexing_follows_the_records_and_skips_what_did_not_change(
    db_session: AsyncSession,
    tenant_factory,
    business_factory,
    location_factory,
    service_factory,
):
    tenant = await tenant_factory()
    business = await business_factory(tenant)
    location = await location_factory(business)
    await service_factory(
        location,
        description_en="A deep-tissue massage with hot stones.",
        description_ar="مساج عميق بالأحجار الساخنة.",
    )
    await set_tenant_scope(db_session, tenant.id)
    embedder = WordEmbedder()
    service = build_knowledge_service(db_session, tenant.id, embedder=embedder)
    review_id = uuid4()

    async def reviews(business_id, *, limit):
        return [SimpleNamespace(id=review_id, rating=2, comment="The room was cold.")]

    service.reviews.list_for_business = reviews  # type: ignore[method-assign]

    assert await service.reindex_business(business.id) == 2
    # Nothing changed: nothing is embedded again.
    calls = embedder.calls
    assert await service.reindex_business(business.id) == 0
    assert embedder.calls == calls

    public = await service.search(
        business.id, "hot stones massage", reader=KnowledgeAudience.PUBLIC
    )
    assert [h.kind for h in public] == [KnowledgeSourceKind.SERVICE_DESCRIPTION]
    # The review is staff text: a customer's assistant never finds it.
    cold = await service.search(business.id, "cold room", reader=KnowledgeAudience.PUBLIC)
    assert cold == []
    staff = await service.search(business.id, "cold room", reader=KnowledgeAudience.STAFF)
    assert [h.kind for h in staff] == [KnowledgeSourceKind.REVIEW]

    # The review is deleted: it leaves the index at the next sweep.
    async def none(business_id, *, limit):
        return []

    service.reviews.list_for_business = none  # type: ignore[method-assign]
    await service.reindex_business(business.id)
    assert await service.search(business.id, "cold room", reader=KnowledgeAudience.STAFF) == []

"""The journal's database guarantees. Needs Postgres.

Isolation is checked by reading as the schema owner, which RLS does not
restrict, so only the repository's own tenant filter can pass it. The balance
trigger is deferred to commit, and a test never commits, so the tests that
exercise it make constraints immediate inside a savepoint.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db.errors import translate_integrity_error
from app.db.session import set_tenant_scope
from app.modules.accounting.dependencies import build_accounting_service
from app.modules.accounting.domain import JournalEntry, JournalLine, SourceType
from app.modules.accounting.models import JournalLineRecord
from app.modules.accounting.repository import JournalRepository, LedgerAccountRepository
from app.modules.accounting.service import Leg


async def _books(db_session, tenant_factory, business_factory):
    tenant = await tenant_factory()
    business = await business_factory(tenant)
    await set_tenant_scope(db_session, tenant.id)
    books = build_accounting_service(db_session, tenant.id)
    await books.setup(business.id, fields={"books_start_date": date(2026, 1, 1)}, actor_id=None)
    return tenant, business, books


async def _sale(books, business, *, amount="115.00", source_id=None, on=date(2026, 2, 1)):
    return await books.post(
        business_id=business.id,
        on=on,
        source_type=SourceType.SALE,
        source_id=source_id or uuid4(),
        kind="issued",
        legs=[
            Leg(key="cash", debit=Decimal(amount)),
            Leg(key="service_revenue", credit=Decimal(amount)),
        ],
    )


async def test_one_tenants_books_are_invisible_to_another(
    db_session, as_owner, tenant_factory, business_factory
):
    tenant, business, books = await _books(db_session, tenant_factory, business_factory)
    await _sale(books, business)
    other = await tenant_factory()

    async with as_owner():
        foreign_accounts = await LedgerAccountRepository(db_session, other.id).list_for_business(
            business.id
        )
        foreign_entries = await JournalRepository(db_session, other.id).list_entries(
            business.id,
            date_from=None,
            date_to=None,
            source_type=None,
            account_id=None,
            limit=10,
            offset=0,
        )
        own = await JournalRepository(db_session, tenant.id).list_entries(
            business.id,
            date_from=None,
            date_to=None,
            source_type=None,
            account_id=None,
            limit=10,
            offset=0,
        )

    assert foreign_accounts == []
    assert foreign_entries == []
    assert len(own) == 1


async def test_a_redelivered_event_posts_nothing_new(db_session, tenant_factory, business_factory):
    _, business, books = await _books(db_session, tenant_factory, business_factory)
    source_id = uuid4()
    first = await _sale(books, business, source_id=source_id)
    again = await _sale(books, business, source_id=source_id)

    assert first is not None and again is not None
    assert again.id == first.id
    lines = (
        await db_session.execute(
            select(JournalLineRecord).where(JournalLineRecord.entry_id == first.id)
        )
    ).scalars()
    assert len(list(lines)) == 2


async def test_the_app_role_cannot_edit_or_delete_a_posted_line(
    db_session, tenant_factory, business_factory
):
    _, business, books = await _books(db_session, tenant_factory, business_factory)
    entry = await _sale(books, business)
    assert entry is not None

    for statement in (
        "UPDATE journal_lines SET debit = debit + 1 WHERE entry_id = :id",
        "DELETE FROM journal_lines WHERE entry_id = :id",
        "UPDATE journal_entries SET memo = 'edited' WHERE id = :id",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with db_session.begin_nested():
                await db_session.execute(text(statement), {"id": entry.id})


async def test_the_database_refuses_an_entry_that_does_not_balance(
    db_session, tenant_factory, business_factory
):
    """The domain refuses one first; this is the backstop for any other writer."""
    tenant, business, books = await _books(db_session, tenant_factory, business_factory)
    accounts = await books.list_accounts(business.id)
    cash, revenue = accounts[0], accounts[-1]
    entry = JournalEntry(
        id=uuid4(),
        tenant_id=tenant.id,
        business_id=business.id,
        posting_date=date(2026, 2, 1),
        source_type=SourceType.MANUAL,
        source_id=uuid4(),
        kind="manual",
        lines=[
            JournalLine(account_id=cash.id, debit=Decimal("10.00")),
            JournalLine(account_id=revenue.id, credit=Decimal("10.00")),
        ],
    )
    repository = JournalRepository(db_session, tenant.id)

    with pytest.raises(IntegrityError) as caught:
        async with db_session.begin_nested():
            await repository.insert_entry(entry)
            # A third line that tips it out of balance, written past the domain.
            await db_session.execute(
                text(
                    "INSERT INTO journal_lines (id, tenant_id, entry_id, business_id, account_id,"
                    " line_no, posting_date, debit, credit)"
                    " VALUES (:id, :tenant, :entry, :business, :account, 3, :day, 5, 0)"
                ),
                {
                    "id": uuid4(),
                    "tenant": tenant.id,
                    "entry": entry.id,
                    "business": business.id,
                    "account": cash.id,
                    "day": date(2026, 2, 1),
                },
            )
            await db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))

    assert translate_integrity_error(caught.value).code == "unbalanced_entry"


async def test_a_balanced_entry_passes_the_trigger(db_session, tenant_factory, business_factory):
    _, business, books = await _books(db_session, tenant_factory, business_factory)
    async with db_session.begin_nested():
        await _sale(books, business)
        await db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))

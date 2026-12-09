from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import Select, delete, func, or_, select, update

from app.db.repository import BaseRepository, TenantScopedRepository
from app.modules.catalog.domain import RATING_PRIOR_MEAN, RATING_PRIOR_WEIGHT
from app.modules.catalog.models import (
    Business,
    BusinessPhoto,
    Location,
    Provider,
    ProviderService,
    Service,
    ServiceCategory,
)


class ServiceCategoryRepository(BaseRepository[ServiceCategory]):
    """The platform's category list. Not tenant-owned: one list for everyone."""

    model = ServiceCategory

    async def list_ordered(self, *, include_inactive: bool = False) -> list[ServiceCategory]:
        stmt = self._base_select().order_by(ServiceCategory.name_en.asc())
        if not include_inactive:
            stmt = stmt.where(ServiceCategory.is_active.is_(True))
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_by_slug(self, slug: str) -> ServiceCategory | None:
        stmt = self._base_select().where(ServiceCategory.slug == slug)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()


class _SoftDeleteAwareRepository[ModelT](TenantScopedRepository[ModelT]):
    """Adds an explicit `include_deleted` switch on top of tenant scoping.

    `SoftDeleteMixin` deliberately does not filter automatically — a booking
    made last month must still be able to resolve the service it used, even
    after the salon retires it. Listing for customers passes the default;
    resolving history passes `include_deleted=True`.
    """

    def _active(self, stmt: Select) -> Select:
        # Declarative attribute; see the note in `TenantScopedRepository._scope`.
        return stmt.where(self.model.is_deleted.is_(False))  # type: ignore[attr-defined]

    async def get(self, id: UUID, *, include_deleted: bool = False) -> ModelT | None:
        stmt = self._scope(self._base_select().where(self.model.id == id))  # type: ignore[attr-defined]
        if not include_deleted:
            stmt = self._active(stmt)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list(
        self, *, limit: int = 20, offset: int = 0, include_deleted: bool = False
    ) -> list[ModelT]:
        stmt = self._scope(self._base_select())
        if not include_deleted:
            stmt = self._active(stmt)
        result = await self.session.execute(stmt.limit(limit).offset(offset))
        return list(result.scalars().all())


class BusinessRepository(_SoftDeleteAwareRepository[Business]):
    model = Business

    async def list_ordered(self, *, limit: int = 20, offset: int = 0) -> list[Business]:
        """This tenant's live businesses, oldest first — so "the first one" is
        stable across calls (the tenant's original storefront)."""
        stmt = (
            self._active(self._scope(self._base_select()))
            .order_by(Business.created_at.asc(), Business.id.asc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def add_rating(self, business_id: UUID, rating: int) -> bool:
        """Adds one rating to the running totals, atomically.

        One `UPDATE ... SET x = x + n` rather than read-modify-write, so two
        reviews landing at once cannot both read the old totals and lose one.
        Returns False if no row in this tenant matched.
        """
        stmt = (
            update(Business)
            .where(Business.id == business_id, Business.tenant_id == self.tenant_id)
            .values(
                rating_count=Business.rating_count + 1,
                rating_sum=Business.rating_sum + rating,
            )
        )
        # Default ("auto") synchronization applies the same increments to a
        # Business already loaded in this session, so a read later in the same
        # transaction does not see the pre-rating totals.
        result = await self.session.execute(stmt)
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def get_by_slug(self, slug: str) -> Business | None:
        stmt = self._active(self._scope(self._base_select().where(Business.slug == slug)))
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()


class BusinessPhotoRepository(TenantScopedRepository[BusinessPhoto]):
    model = BusinessPhoto

    async def list_for_business(self, business_id: UUID) -> list[BusinessPhoto]:
        """Cover first, then the gallery in its order."""
        stmt = self._scope(
            self._base_select().where(BusinessPhoto.business_id == business_id)
        ).order_by(
            (BusinessPhoto.kind != "cover"),
            BusinessPhoto.position.asc(),
            BusinessPhoto.created_at.asc(),
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_cover(self, business_id: UUID) -> BusinessPhoto | None:
        stmt = self._scope(
            self._base_select().where(
                BusinessPhoto.business_id == business_id, BusinessPhoto.kind == "cover"
            )
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def gallery_stats(self, business_id: UUID) -> tuple[int, int]:
        """How many gallery photos, and the highest position in use (-1 if none)."""
        stmt = self._scope(
            select(
                func.count(BusinessPhoto.id), func.coalesce(func.max(BusinessPhoto.position), -1)
            )
            .select_from(BusinessPhoto)
            .where(BusinessPhoto.business_id == business_id, BusinessPhoto.kind == "gallery")
        )
        count, top = (await self.session.execute(stmt)).one()
        return int(count), int(top)

    async def delete(self, photo: BusinessPhoto) -> None:
        await self.session.delete(photo)


class LocationRepository(_SoftDeleteAwareRepository[Location]):
    model = Location

    async def slugs_starting_with(self, prefix: str) -> set[str]:
        """Every slug in this tenant that begins with `prefix`, deleted branches
        included: the unique constraint counts them too."""
        stmt = self._scope(select(Location.slug).where(Location.slug.startswith(prefix)))
        return set((await self.session.execute(stmt)).scalars().all())

    async def list_for_business(self, business_id: UUID) -> list[Location]:
        stmt = self._active(
            self._scope(self._base_select().where(Location.business_id == business_id))
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())


class ServiceRepository(_SoftDeleteAwareRepository[Service]):
    model = Service

    async def list_for_location(self, location_id: UUID) -> list[Service]:
        stmt = self._active(
            self._scope(self._base_select().where(Service.location_id == location_id))
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())


class ProviderRepository(_SoftDeleteAwareRepository[Provider]):
    model = Provider

    async def list_for_location(self, location_id: UUID) -> list[Provider]:
        stmt = self._active(
            self._scope(self._base_select().where(Provider.location_id == location_id))
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def is_qualified(self, provider_id: UUID, service_id: UUID) -> bool:
        """Booking calls this before accepting a provider for a service."""
        stmt = select(ProviderService).where(
            ProviderService.tenant_id == self.tenant_id,
            ProviderService.provider_id == provider_id,
            ProviderService.service_id == service_id,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none() is not None

    def assign_service(self, provider_id: UUID, service_id: UUID) -> ProviderService:
        assignment = ProviderService(
            tenant_id=self.tenant_id, provider_id=provider_id, service_id=service_id
        )
        self.session.add(assignment)
        return assignment

    async def unassign_service(self, provider_id: UUID, service_id: UUID) -> bool:
        """Removes the pair. False when it was not assigned, which is not an error."""
        stmt = delete(ProviderService).where(
            ProviderService.tenant_id == self.tenant_id,
            ProviderService.provider_id == provider_id,
            ProviderService.service_id == service_id,
        )
        result = await self.session.execute(stmt)
        return bool(getattr(result, "rowcount", 0))

    async def list_assignments(self, location_id: UUID) -> list[ProviderService]:
        """Every provider-service pair at one branch, for the dashboard.

        Deleted providers drop out: their rows outlive them (soft delete), but
        they perform nothing any more.
        """
        stmt = (
            select(ProviderService)
            .join(Provider, Provider.id == ProviderService.provider_id)
            .where(
                ProviderService.tenant_id == self.tenant_id,
                Provider.tenant_id == self.tenant_id,
                Provider.location_id == location_id,
                Provider.is_deleted.is_(False),
            )
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())


# --- public marketplace reads --------------------------------------------
#
# Everything above this line is tenant-scoped: a repository instance is fixed
# to one tenant and structurally cannot read another's rows. The marketplace is
# the one place that rule cannot apply — a customer searching for "haircut in
# Riyadh" has no tenant yet, and finding one is the entire point (ADR-0010).
#
# So `PublicCatalogRepository` extends `BaseRepository`, not
# `TenantScopedRepository`, and pays for that with a different restriction:
# every query below is confined to rows a business has published, by the
# `_PUBLIC_*` predicates. It is read-only — there is deliberately no `add`.


def _public_business() -> list:
    """What makes a business publicly visible.

    Four separate flags, because they mean four different things and a
    listing must satisfy all of them:

      - `is_deleted`         — retired; the row survives only for historical
                               bookings.
      - `is_active`          — switched off entirely; nothing it owns is
                               bookable.
      - `is_listed`          — trading normally, but the owner chose not to
                               advertise on Nuvyra.
      - `hidden_by_billing`  — trading normally, but not advertised because an
                               invoice is 21 days unpaid (docs/11 §8).

    Returned as a list of clauses so callers can splat it into `.where()`.
    """
    return [
        Business.is_deleted.is_(False),
        Business.is_active.is_(True),
        Business.is_listed.is_(True),
        Business.hidden_by_billing.is_(False),
    ]


def _public_location() -> list:
    return [Location.is_deleted.is_(False), Location.is_active.is_(True)]


def _public_service() -> list:
    return [Service.is_deleted.is_(False), Service.is_active.is_(True)]


def _public_provider() -> list:
    return [Provider.is_deleted.is_(False), Provider.is_active.is_(True)]


def _folded(column: Any) -> Any:
    """A text column with its accents removed, for accent-insensitive search."""
    return func.unaccent(column)


class PublicCatalogRepository(BaseRepository[Business]):
    """Cross-tenant reads of published catalog rows, for the marketplace.

    Two independent controls stand between this class and a leak, and they are
    deliberately not the same control twice:

      1. Every method here filters on the `_PUBLIC_*` predicates above, so an
         unlisted or retired business is invisible even to a correct query.
      2. Postgres RLS (migration `d0e1f2a3b4c5`) grants a matching SELECT-only
         policy that is gated on `app.discovery_mode`. Even if a predicate
         above were dropped by mistake, the database still refuses to return an
         unlisted row, and still refuses every write.

    The RLS policy is the reason `set_discovery_scope` must be called before
    anything here runs — without it these queries return nothing at all, which
    is the correct failure direction.
    """

    model = Business

    async def search(
        self,
        *,
        term: str | None = None,
        city: str | None = None,
        category: str | None = None,
        bounding_box: tuple[float, float, float, float] | None = None,
        order: Literal["name", "rating", "price_asc", "price_desc"] = "name",
        limit: int = 20,
        offset: int = 0,
    ) -> list[tuple[Business, Location, Decimal | None, str | None]]:
        """Published branches matching the filters, as marketplace cards.

        The unit of the result is a *branch*, not a business: a customer books
        at one address, and a chain's Riyadh and Jeddah branches are different
        answers to "near me". A business with three branches is three cards.

        Returns `(business, location, starting_price, currency)`. The price is
        the cheapest bookable service at that branch — the "from 150 SAR" on a
        listing card — computed as a correlated subquery so it costs one query
        rather than one per row.
        """
        cheapest = (
            select(func.min(Service.price))
            .where(Service.location_id == Location.id, *_public_service())
            .correlate(Location)
            .scalar_subquery()
        )
        currency = (
            select(Service.currency)
            .where(Service.location_id == Location.id, *_public_service())
            .correlate(Location)
            .order_by(Service.price.asc())
            .limit(1)
            .scalar_subquery()
        )

        stmt = (
            select(Business, Location, cheapest, currency)
            .join(Location, Location.business_id == Business.id)
            .where(*_public_business(), *_public_location())
        )

        if term:
            # Matches the business itself or anything it sells, so "haircut"
            # finds a salon that never mentions the word in its own name.
            # Bilingual on both sides (ADR-0004): a customer typing Arabic must
            # match `name_ar`, and neither language is the canonical one.
            #
            # Accent-folded on both sides (`unaccent`, migration e7f8a9b0c1d2):
            # "Lumiere" must find "Lumière Spa". The term arrives with `%` and
            # `_` already escaped (`discovery.domain.normalize_search_term`).
            pattern = func.unaccent(f"%{term}%")
            sells_it = (
                select(Service.id)
                .where(
                    Service.location_id == Location.id,
                    *_public_service(),
                    or_(
                        _folded(Service.name_en).ilike(pattern),
                        _folded(Service.name_ar).ilike(pattern),
                        Service.category_id.in_(
                            select(ServiceCategory.id).where(
                                or_(
                                    _folded(ServiceCategory.name_en).ilike(pattern),
                                    _folded(ServiceCategory.name_ar).ilike(pattern),
                                )
                            )
                        ),
                    ),
                )
                .correlate(Location)
                .exists()
            )
            stmt = stmt.where(
                or_(
                    _folded(Business.name_en).ilike(pattern),
                    _folded(Business.name_ar).ilike(pattern),
                    _folded(Business.description_en).ilike(pattern),
                    _folded(Business.description_ar).ilike(pattern),
                    sells_it,
                )
            )

        if city:
            # Equality on the generated `lower(city)` column, so the index is usable
            # under RLS (migration a1d2e3f4b5c6). Accents are not folded here:
            # cities come from a short list, unlike the free text of `term`.
            stmt = stmt.where(Location.city_key == city.strip().lower())

        if category:
            offers_category = (
                select(Service.id)
                .where(
                    Service.location_id == Location.id,
                    *_public_service(),
                    # The slug is what the marketplace's filter sends; a name
                    # in either language is what the assistant sends when a
                    # customer types "nails".
                    Service.category_id.in_(
                        select(ServiceCategory.id).where(
                            or_(
                                ServiceCategory.slug == category.lower(),
                                func.lower(ServiceCategory.name_en) == category.lower(),
                                ServiceCategory.name_ar == category,
                            )
                        )
                    ),
                )
                .correlate(Location)
                .exists()
            )
            stmt = stmt.where(offers_category)

        if bounding_box is not None:
            # A cheap, index-friendly prefilter. The exact great-circle
            # distance is computed in `domain.distance_km` afterwards, because
            # a bounding box is a square and the customer asked for a circle.
            min_lat, max_lat, min_lng, max_lng = bounding_box
            stmt = stmt.where(
                Location.latitude.is_not(None),
                Location.longitude.is_not(None),
                Location.latitude.between(min_lat, max_lat),
                Location.longitude.between(min_lng, max_lng),
            )

        # A stable total order. Without the id tiebreak, two branches with the
        # same name can swap places between pages and a customer sees one twice
        # while never seeing the other.
        if order == "rating":
            # `domain.rating_score`, in SQL so the database can order and page
            # by it. Count breaks ties so more evidence wins between equals.
            score = (Business.rating_sum + RATING_PRIOR_MEAN * RATING_PRIOR_WEIGHT) / (
                Business.rating_count + RATING_PRIOR_WEIGHT
            )
            stmt = stmt.order_by(
                score.desc(),
                Business.rating_count.desc(),
                Business.name_en.asc(),
                Location.id.asc(),
            )
        elif order in ("price_asc", "price_desc"):
            # The card's own "from" price. A branch with nothing priced has no
            # place on a price scale, so it goes last either way.
            by_price = cheapest.asc() if order == "price_asc" else cheapest.desc()
            stmt = stmt.order_by(by_price.nulls_last(), Business.name_en.asc(), Location.id.asc())
        else:
            stmt = stmt.order_by(Business.name_en.asc(), Location.id.asc())
        stmt = stmt.limit(limit).offset(offset)

        result = await self.session.execute(stmt)
        return [(row[0], row[1], row[2], row[3]) for row in result.all()]

    async def get_business_by_slug(self, slug: str) -> Business | None:
        """The storefront lookup. `slug` is globally unique (docs/08 §147)."""
        stmt = select(Business).where(Business.slug == slug, *_public_business())
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_locations(self, business_id: UUID) -> list[Location]:
        stmt = (
            select(Location)
            .where(Location.business_id == business_id, *_public_location())
            .order_by(Location.name_en.asc(), Location.id.asc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def list_services(self, location_ids: list[UUID]) -> list[Service]:
        if not location_ids:
            return []
        stmt = (
            select(Service)
            .where(Service.location_id.in_(location_ids), *_public_service())
            .order_by(Service.price.asc(), Service.id.asc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def list_providers(self, location_ids: list[UUID]) -> list[Provider]:
        if not location_ids:
            return []
        stmt = (
            select(Provider)
            .where(Provider.location_id.in_(location_ids), *_public_provider())
            .order_by(Provider.name_en.asc(), Provider.id.asc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def list_qualified_provider_ids(self, service_id: UUID) -> list[UUID]:
        """Providers who may actually perform this service.

        Discovery needs this to answer "who is free on Tuesday" without
        offering a stylist the salon never qualified — the same question
        `is_qualified` answers for booking, asked in the other direction.
        """
        stmt = (
            select(ProviderService.provider_id)
            .join(Provider, Provider.id == ProviderService.provider_id)
            .where(ProviderService.service_id == service_id, *_public_provider())
            .order_by(Provider.name_en.asc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_public_service(self, service_id: UUID) -> Service | None:
        stmt = select(Service).where(Service.id == service_id, *_public_service())
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    # --- photos (published businesses only; RLS `public_discovery` agrees) ---

    async def covers_for(self, business_ids: list[UUID]) -> dict[UUID, BusinessPhoto]:
        """Each listed business's cover, for search cards. One query, not N."""
        if not business_ids:
            return {}
        stmt = select(BusinessPhoto).where(
            BusinessPhoto.business_id.in_(business_ids),
            BusinessPhoto.kind == "cover",
            BusinessPhoto.business_id.in_(select(Business.id).where(*_public_business())),
        )
        result = await self.session.execute(stmt)
        return {photo.business_id: photo for photo in result.scalars().all()}

    async def photos_for(self, business_id: UUID) -> list[BusinessPhoto]:
        """A listed business's photos, cover first, for its storefront."""
        stmt = (
            select(BusinessPhoto)
            .where(
                BusinessPhoto.business_id == business_id,
                BusinessPhoto.business_id.in_(select(Business.id).where(*_public_business())),
            )
            .order_by(
                (BusinessPhoto.kind != "cover"),
                BusinessPhoto.position.asc(),
                BusinessPhoto.created_at.asc(),
            )
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def get_public_photo(self, photo_id: UUID) -> BusinessPhoto | None:
        stmt = select(BusinessPhoto).where(
            BusinessPhoto.id == photo_id,
            BusinessPhoto.business_id.in_(select(Business.id).where(*_public_business())),
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

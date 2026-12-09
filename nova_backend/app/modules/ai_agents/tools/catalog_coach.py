"""ai_agents · tools — the catalog coach: what keeps the listing incomplete or a
service unbookable.

Read-only. The coach proposes fixes with `propose_action` (the analyst's tool,
restricted to the coach's kinds by `AgentSpec.proposal_kinds`). The owner
applies each one on the Catalog pages, so a mistaken reading changes nothing.
"""

import re
from typing import TYPE_CHECKING, Any

from app.modules.ai_agents.tools.base import Result, ToolkitBase

if TYPE_CHECKING:  # pragma: no cover
    from app.modules.ai_agents.service import TenantServices

#: Gaps listed per kind. More is a to-do list for the Catalog page, not a reply.
MAX_LISTED = 8
#: Fewer photos than this and the storefront looks empty.
FEW_PHOTOS = 3

_ARABIC = re.compile(r"[؀-ۿ]")

#: What each gap counts, named as `propose_action` cites it.
GAP_METRICS = (
    "unbookable_services",
    "missing_translations",
    "providers_without_hours",
    "photos",
    "unplaced_branches",
    "listing_visibility",
)


def _blank(text: str | None) -> bool:
    return not (text or "").strip()


def _needs_arabic(name_en: str | None, name_ar: str | None) -> bool:
    """The Arabic name is missing, not Arabic, or the English one copied."""
    ar = (name_ar or "").strip()
    return not ar or not _ARABIC.search(ar) or ar == (name_en or "").strip()


class CatalogCoachTools(ToolkitBase):
    async def list_listing_gaps(self) -> Result:
        """What keeps this business's listing incomplete: services nobody can book
        (and why), missing English or Arabic text, providers without working hours,
        too few photos, branches not on the map, and whether the listing is shown.
        Each list names its metric for propose_action."""

        async def work(services: "TenantServices") -> Result:
            catalog = services.catalog
            business = await catalog.get_business(self._business())
            photos = await catalog.list_photos(business.id)

            unbookable: list[dict[str, Any]] = []
            translations: list[dict[str, Any]] = []
            no_hours: list[dict[str, Any]] = []
            unplaced: list[dict[str, Any]] = []

            if _blank(business.description_en) or _blank(business.description_ar):
                translations.append(
                    {
                        "what": "business description",
                        "missing": "english" if _blank(business.description_en) else "arabic",
                    }
                )

            for branch in await catalog.list_locations(business.id):
                if branch.latitude is None or branch.longitude is None:
                    unplaced.append({"location_id": str(branch.id), "branch": self._name(branch)})

                working: set[Any] = set()
                for provider in await catalog.list_providers(branch.id):
                    if not provider.is_active:
                        continue
                    if await services.booking.get_provider_schedule(provider.id):
                        working.add(provider.id)
                    else:
                        no_hours.append(
                            {
                                "provider_id": str(provider.id),
                                "provider": self._name(provider),
                                "branch": self._name(branch),
                            }
                        )

                qualified: dict[Any, set[Any]] = {}
                for pair in await catalog.list_assignments(branch.id):
                    qualified.setdefault(pair.service_id, set()).add(pair.provider_id)

                for service in await catalog.list_services(branch.id):
                    if not service.is_active:
                        continue
                    performers = qualified.get(service.id, set())
                    if not performers:
                        reason = "no provider is assigned to it"
                    elif not performers & working:
                        reason = "its providers have no working hours"
                    else:
                        reason = None
                    if reason:
                        unbookable.append(
                            {
                                "service_id": str(service.id),
                                "service": self._name(service),
                                "branch": self._name(branch),
                                "reason": reason,
                            }
                        )
                    missing = [
                        part
                        for part, gap in (
                            ("arabic name", _needs_arabic(service.name_en, service.name_ar)),
                            ("english description", _blank(service.description_en)),
                            ("arabic description", _blank(service.description_ar)),
                        )
                        if gap
                    ]
                    if missing:
                        translations.append(
                            {
                                "service_id": str(service.id),
                                "service": self._name(service),
                                "missing": ", ".join(missing),
                            }
                        )

            shown = business.is_listed and not business.hidden_by_billing
            self.deps.artifacts.metrics_used |= set(GAP_METRICS)
            return {
                "unbookable_services": {
                    "count": len(unbookable),
                    "items": unbookable[:MAX_LISTED],
                },
                "missing_translations": {
                    "count": len(translations),
                    "items": translations[:MAX_LISTED],
                },
                "providers_without_hours": {
                    "count": len(no_hours),
                    "items": no_hours[:MAX_LISTED],
                },
                "photos": {
                    "count": len(photos),
                    "has_cover": any(p.kind == "cover" for p in photos),
                    "too_few": len(photos) < FEW_PHOTOS,
                },
                "unplaced_branches": {"count": len(unplaced), "items": unplaced[:MAX_LISTED]},
                "listing_visibility": {
                    "shown_on_marketplace": shown,
                    "hidden_by_owner": not business.is_listed,
                    "hidden_for_billing": business.hidden_by_billing,
                },
            }

        return await self._call("list_listing_gaps", work)

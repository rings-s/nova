"""ai_agents · tools — the shift lead: today's sheet, its gaps, and the walk-in line.

Read-only, and only what any member of the salon already sees over HTTP
(`require_staff`): the provider calendar and the queue board. No customer is
named. The front desk has the board for that, and a name is not something the
model needs to say who is next.
"""

from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.config import get_settings
from app.core.exceptions import NotFoundError
from app.modules.ai_agents.tools.base import Result, ToolkitBase, _local

if TYPE_CHECKING:  # pragma: no cover
    from app.modules.ai_agents.service import TenantServices

#: Appointments listed per provider. A day sheet longer than this is the
#: calendar's job, not a chat reply's.
MAX_BOOKINGS_PER_PROVIDER = 12
#: Places in line listed per queue.
MAX_QUEUE_ENTRIES = 15
#: The next appointments called out across the branch: "who's next?".
NEXT_UP = 3
#: Bookings that are gone from the day: listed nowhere, counted apart.
_GONE = frozenset({"cancelled", "no_show"})
#: A queue entry still on the floor.
_ON_THE_FLOOR = frozenset({"waiting", "called", "checked_in", "in_service", "missed"})


def _zone(timezone: str) -> ZoneInfo:
    try:
        return ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(get_settings().default_timezone)


def _span(starts_at: datetime, ends_at: datetime, zone: ZoneInfo) -> str:
    """`14:00-16:30`, in the branch's local time."""
    return f"{starts_at.astimezone(zone):%H:%M}-{ends_at.astimezone(zone):%H:%M}"


class FrontDeskTools(ToolkitBase):
    async def get_day_schedule(
        self, location_id: str | None = None, day: date | None = None
    ) -> Result:
        """One day at a branch (default: every branch, today): each provider's
        appointments with time, service and status, their free gaps, and who is
        next. location_id comes from list_branches. No customer names."""

        async def work(services: "TenantServices") -> Result:
            now = datetime.now(UTC)
            branches = []
            for location in await self._desk_branches(services, location_id):
                branches.append(await self._branch_day(services, location, day, now))
            return {"branches": branches}

        return await self._call("get_day_schedule", work)

    async def get_queue_board(self, location_id: str | None = None) -> Result:
        """The walk-in line at a branch (default: every branch): each queue, open
        or closed, and each place in line with its service, status and estimated
        wait. No customer names."""

        async def work(services: "TenantServices") -> Result:
            queues: list[dict[str, Any]] = []
            for location in await self._desk_branches(services, location_id):
                service_names = await self._service_names(services, location.id)
                for queue in await services.queue.list_queues(location.id):
                    board = await services.queue.list_board(queue.id)
                    on_floor = [p for p in board if str(p.entry.status) in _ON_THE_FLOOR]
                    waiting = [p for p in on_floor if str(p.entry.status) == "waiting"]
                    queues.append(
                        {
                            "branch": self._name(location),
                            "queue": self._name(queue),
                            "is_open": queue.is_open,
                            "waiting": len(waiting),
                            "entries": [
                                {
                                    "place_in_line": position.place_in_line,
                                    "status": str(position.entry.status),
                                    "service": service_names.get(position.entry.service_id),
                                    "party_size": position.entry.party_size,
                                    "estimated_wait_minutes": position.estimated_wait_minutes,
                                }
                                for position in on_floor[:MAX_QUEUE_ENTRIES]
                            ],
                        }
                    )
            return {"queues": queues}

        return await self._call("get_queue_board", work)

    # --- internals ---------------------------------------------------------

    async def _desk_branches(
        self, services: "TenantServices", location_id: str | None
    ) -> list[Any]:
        """This business's branches, or the one named. The id is checked to be
        one of them, never trusted from the model."""
        branches = await services.catalog.list_locations(self._business())
        wanted = (location_id or "").strip()
        if not wanted or wanted.lower() in {"all", "any", "none", "null"}:
            return branches
        chosen = [b for b in branches if str(b.id) == wanted]
        if not chosen:
            raise NotFoundError("There is no such branch in this business: call list_branches.")
        return chosen

    async def _service_names(
        self, services: "TenantServices", location_id: UUID
    ) -> dict[UUID, str]:
        return {s.id: self._name(s) for s in await services.catalog.list_services(location_id)}

    async def _branch_day(
        self, services: "TenantServices", location: Any, day: date | None, now: datetime
    ) -> dict[str, Any]:
        zone = _zone(location.timezone)
        local_day = day or now.astimezone(zone).date()
        starts = datetime.combine(local_day, datetime.min.time(), tzinfo=zone).astimezone(UTC)
        ends = starts + timedelta(days=1)
        service_names = await self._service_names(services, location.id)

        providers: list[dict[str, Any]] = []
        upcoming: list[tuple[datetime, str, str | None]] = []
        cancelled = 0
        for provider in await services.catalog.list_providers(location.id):
            if not provider.is_active:
                continue
            bookings = await services.booking.list_for_provider(
                provider.id, date_from=starts, date_to=ends
            )
            kept = [b for b in bookings if str(b.status) not in _GONE]
            cancelled += len(bookings) - len(kept)
            # Only what is still ahead: a gap this morning is no use this afternoon.
            remaining_from = max(starts, now)
            gaps = (
                await services.booking.free_time(
                    provider.id, date_from=remaining_from, date_to=ends, now=now
                )
                if remaining_from < ends
                else []
            )
            name = self._name(provider)
            for booking in kept:
                if booking.slot.starts_at >= now and str(booking.status) != "completed":
                    upcoming.append(
                        (booking.slot.starts_at, name, service_names.get(booking.service_id))
                    )
            providers.append(
                {
                    "provider": name,
                    "appointments": [
                        {
                            "time": _span(b.slot.starts_at, b.slot.ends_at, zone),
                            "service": service_names.get(b.service_id),
                            "status": str(b.status),
                        }
                        for b in kept[:MAX_BOOKINGS_PER_PROVIDER]
                    ],
                    "appointment_count": len(kept),
                    "free_gaps": [_span(g.starts_at, g.ends_at, zone) for g in gaps],
                }
            )

        upcoming.sort(key=lambda item: item[0])
        return {
            "branch": self._name(location),
            "location_id": str(location.id),
            "day": local_day.isoformat(),
            "timezone": zone.key,
            "appointment_count": sum(p["appointment_count"] for p in providers),
            "cancelled_or_no_show": cancelled,
            "next_up": [
                {
                    "local_time": _local(starts_at, zone.key, locale=self.deps.locale),
                    "provider": provider_name,
                    "service": service,
                }
                for starts_at, provider_name, service in upcoming[:NEXT_UP]
            ],
            "providers": providers,
        }

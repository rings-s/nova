# 0026 — Verticals, Bookable Resources, and Clinics Without Clinical Records

## Status

Proposed — 2026-12-10. Nothing here is built yet. Schema work starts once it is accepted, in the
order given under "Consequences". Packages, memberships, gift cards, recurring series and the
waitlist are left to a later ADR, because they change the books (prepaid credit is a liability
until used, docs/16).

## Context

Nuvyra will take clinics after salons and spas. Two choices made on 2026-12-09 bound the work:

- **Booking and front desk only.** No diagnoses, treatment notes, prescriptions, medical records,
  NPHIES claims or e-prescriptions. Nuvyra books the visit, collects forms and payment, reminds
  and checks the patient in; the clinic's own systems hold the medical record.
- **Cash-pay aesthetic clinics first**: dermatology and aesthetics, laser, cosmetic dentistry,
  physiotherapy, nutrition. They work closest to a spa and need no insurance integration.

The code is salon-shaped today:

- `businesses` says nothing about what kind of business it is, and `service_categories` are one
  global list (`catalog/models.py`).
- A booking holds exactly one `provider_id`, and the only double-booking guard is
  `ex_bookings_no_provider_overlap` (`alembic/versions/b2c3d4e5f6a7_create_bookings.py`) with the
  per-provider advisory lock in `booking/repository.py`. Nothing models a room, a chair or a
  device. A spa's treatment room or a clinic's laser can be booked twice at once.
- A `Provider` has a name, a title and one `location_id`. A `Customer` has a name, phone, email
  and consents, but no date of birth, no gender, and no way for a guardian to book for a child:
  `uq_customers_tenant_phone` makes the phone the customer's identity within a tenant.
- There are no intake or consent forms. Staff type whatever they learn into `bookings.notes` and
  `customers.notes`.
- Agents, notifications and the WhatsApp templates speak about salons.

If clinics arrive before a seam exists, every difference becomes an `if clinic:` scattered through
the modules, or a fork. Both cost more than building the seam while salons are the only users, and
salons need most of it anyway: spas need rooms, many customers want a female provider, and laser
and hair dye need a consent form.

## Decision

### 1. A business has a vertical

`businesses.vertical` is a `BusinessVertical` (`catalog/domain.py`) stored with `EnumValue`:
`salon`, `barber`, `spa`, `clinic`. It is required at creation, and existing rows are backfilled
to `salon`.

A **vertical changes behaviour**. A **specialty** (dermatology, laser, dental, physiotherapy,
nutrition) changes only which categories are offered. So specialties are service categories,
not verticals, and adding one needs no code.

The vertical decides:

- **Categories.** `service_categories.vertical` is nullable; null means "offered to every
  vertical". A business picks from its own vertical's list and the shared one.
- **Words.** The web app maps a handful of terms by vertical (customer → patient, provider →
  practitioner, service → treatment) in one new vocabulary module beside the i18n dictionaries, each with its Arabic.
  Screens ask for the term, never for the vertical.
- **What makes sense.** A pure table, `VERTICAL_RULES` in `catalog/domain.py`: whether the walk-in
  queue is offered, whether services must name a licensed practitioner, and which agent
  instructions apply. Plans (`billing/domain.py`) still decide what is paid for. A feature must
  be allowed by both.
- **Agents.** `ai_agents/agents.py` appends a per-vertical block to each agent's instructions
  (section 5).
- **Marketplace.** `/discover` filters by vertical, and a clinic is never ranked among salons.

### 2. Rooms, chairs and devices are bookable resources

New tables are tenant-owned, with forced RLS and the `tenant_isolation` policy (copied from the
`_TENANT_TABLES` loop):

- **`resources`**: `location_id`, `kind` (`room | chair | device`), `name_en`/`name_ar`,
  `position`, `is_active`.
- **`service_resource_requirements`**: a service may need several resources, each one "any of
  these interchangeable resources". A laser treatment needs one of the two laser rooms and the
  laser device. A row is `(service_id, requirement_no, resource_id)`.
- **`booking_resources`**: `(booking_id, resource_id, blocked_from, blocked_until, active)`, with
  `ex_booking_resources_no_overlap EXCLUDE USING gist (resource_id WITH =,
  tstzrange(blocked_from, blocked_until, '[)') WITH &&) WHERE (active)`.

  `active` follows the booking's status. The repository sets it in the same transaction as every
  booking transition, so the constraint never sees a cancelled booking's room. It is a column
  rather than a join because an exclusion constraint can read only its own row.

**Buffers.** `services.buffer_before_minutes` and `buffer_after_minutes` (default 0) cover set-up
and clean-up. A buffer blocks the provider and the resources, but the customer is never shown it.
Bookings gain `blocked_from`/`blocked_until` (backfilled to `starts_at`/`ends_at`), and
`ex_bookings_no_provider_overlap` is rebuilt over them. `starts_at`/`ends_at` stay the times the
customer sees.

**Availability.** `generate_availability` (`booking/domain.py`) stays pure. It also receives, for
each requirement, the taken spans of every candidate resource. A slot is offered when the provider
is free and every requirement has at least one free resource for the whole blocked range.
`BookingService.create` takes the provider's advisory lock and then each resource's, in sorted
order (as visits already lock calendars), and assigns the first free resource by `position`.
Staff may move a booking to another resource that satisfies the same requirement.
`chain_visit_slots` is unchanged: it chains per-leg availability, which now includes resources.

A service with no requirements behaves exactly as today, so salons that never configure a room
see no change.

### 3. Who people are

**Providers**

- `gender` (`female | male`, nullable) and `languages`.
- `licence_number` and `licence_expires_on`: for a clinic, the SCFHS registration. A clinic
  service flagged `requires_licensed_practitioner` can be assigned (`qualify`) only to a provider
  with an unexpired licence. The worker warns the owner 30 days before expiry.
- **More than one branch.** `provider_locations (provider_id, location_id)`.
  `providers.location_id` stays as the home branch. Schedules already carry `location_id`.
- Customers and the marketplace can ask for a female provider: an availability filter, offered
  by every vertical.

**Customers**

- `date_of_birth` and `gender`, both optional, entered by the customer or by staff.
- **Dependents.** `customers.guardian_id` (a nullable self-reference). A dependent may have no
  phone of its own: `phone` becomes nullable only when `guardian_id` is set (a check
  constraint), and `uq_customers_tenant_phone` becomes partial (`WHERE phone IS NOT NULL`).
  Messages about a dependent's booking go to the guardian, under the guardian's consents.
  - `resolve_booking_customer` (`booking/dependencies.py`) accepts `for_dependent_id`, which must
    name a dependent of the caller's own customer record.
  - `CustomerService.ensure_for_user` never claims a dependent.

### 4. Intake and consent forms

- **`form_templates`**: tenant-owned; `business_id`, `kind` (`intake | consent`), `version`,
  bilingual title and body, and fields as JSON (text, choice, yes/no, date).
  - Publishing a change creates a new version. A version that has been signed is never edited.
  - Nuvyra ships starter templates per vertical (patch test, laser consent, a medical-history
    questionnaire), which an owner copies and adapts.
- **`service_forms`**: which templates a service needs, and when (before the visit or at
  check-in).
- **`form_submissions`**: `template_id` and `version`, `customer_id`, `booking_id`, the answers,
  the signer's typed name and acceptance, and `signed_at`.
  - The table is **append-only**: `nova_app` has no UPDATE or DELETE, as with `tax_invoices`, and
    it is listed in `admin/domain.READ_ONLY_TABLES`.
  - A correction is a new submission.
- The customer fills the form in the web app, from a link sent with the booking confirmation
  (WhatsApp or email) and signed with a purpose token (`security.issue_purpose_token`). Staff can
  also fill it at the desk, on the customer's behalf.

**Forms are the one place health information is allowed.** A laser consent asks about pregnancy
and medication, and a medical-history form asks about allergies. Under PDPL that is sensitive data
even though Nuvyra keeps no medical record. So:

- answers are read only with a new permission, `view_forms` (owner, manager, and the provider of
  that booking);
- the console masks `form_submissions.answers` (`display_value`);
- no agent tool, analytics fact, knowledge chunk or notification ever carries an answer;
- answers are scrubbed after a retention period set per business (default to be decided with
  counsel); the record that a form was signed is kept.

### 5. Clinics get no clinical records, and the guardrails make that hold

Nuvyra stores no diagnosis, treatment note, prescription or result. The decision holds only if
nothing lets that content in sideways:

- **Notes.** For the clinic vertical, the web app labels `bookings.notes` and `customers.notes`
  "Front-desk notes — no medical information" and shows why. Forms are the place for health
  answers.
- **Agents and Sara.** The clinic block in the agents' instructions limits them to booking,
  rescheduling, prices, hours, preparation instructions and the cancellation policy. They refuse
  medical advice, triage and any judgement on symptoms, and for anything urgent they give a
  fixed emergency reply.
  - It is enforced, not only asked for: an output validator (as `in_app_language` is), sending
    the reply back once, then falling back.
  - An assistant that triages starts to look like regulated medical software, which Nuvyra is
    not.
- **Messages.** For the clinic vertical, WhatsApp templates and emails name the business, branch
  and time, never the service. A service name can itself be health information.
- **Console and analytics.** Clinical columns don't exist, so there is nothing more to exclude;
  `form_submissions` is masked as above.
- **Threat model.** docs/14 gains an entry for health data in forms and free-text notes.

Changing this decision (keeping clinical records, an EMR integration over FHIR, NPHIES) needs a
new ADR. It would bring a separate `clinical` module with its own encryption keys, read auditing
and retention.

## Consequences

**Build order.** Each step ships to salons before the next:

1. The vertical (migration with backfill, `VERTICAL_RULES`, vocabulary, marketplace filter).
2. Provider and customer fields, provider branches, dependents.
3. Resources and buffers (the `bookings` constraint rebuild, availability, locking, staff UI in
   Catalog).
4. Forms (templates, submissions, the signing link, `view_forms`).
5. The clinic vertical itself: categories, starter templates, the agent block and validator,
   message templates, notes labelling, and the threat-model entry. Then the 2–3 clinic pilot.

**Migrations.** Every new tenant table needs the RLS loop, and the append-only tables need their
grants trimmed. `tests/test_row_level_security.py` checks both. Rebuilding
`ex_bookings_no_provider_overlap` over `blocked_from`/`blocked_until` takes a lock on `bookings`,
so run it while traffic is low.

**Tests.**

- `test_domain.py`: availability with resources and buffers, and the vertical rules.
- `test_repository.py`: isolation for each new table.
- `test_router.py`: dependents, `for_dependent_id` ownership, and `view_forms`.
- `tests/test_route_guards.py`: lists `view_forms`.
- Overlap tests for resources, in the style of the provider-overlap tests.
- An agent turn test: the clinic validator refuses medical advice.

**New error codes.** For example `resource_unavailable`, `licence_expired` and
`form_required`. Each goes in docs/15 and `ar/errors.js`.

**Not decided here.**

- Packages and memberships, gift cards, promo codes: a later ADR, because of deferred revenue in
  `accounting/posting.py` and voucher handling under ZATCA.
- Recurring series and the waitlist.
- The retention period for form answers.
- Whether `barber` needs anything a `salon` does not.

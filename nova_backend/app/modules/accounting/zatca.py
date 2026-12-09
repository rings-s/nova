"""accounting · DOMAIN layer — ZATCA (Fatoora) e-invoicing, Phase 1.

Pure. A simplified tax invoice in Saudi Arabia carries a QR code holding five
fields as tag-length-value bytes, base64-encoded (ZATCA, "E-Invoicing Detailed
Guidelines", Phase 1 / generation):

    1  seller name            3  timestamp (ISO 8601)    5  VAT total
    2  VAT registration no.   4  invoice total with VAT

Phase 2 (integration) adds a cryptographic stamp, UBL XML and reporting to
ZATCA's API. Nothing here calls ZATCA; the invoice row already keeps what Phase
2 builds on: a UUID, a gapless counter (ICV) and the previous invoice's hash
(PIH), chained the way Phase 2 chains them.
"""

import base64
import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

#: ZATCA's fixed "previous invoice hash" for a device's first invoice: the
#: base64 of the hex SHA-256 of "0".
FIRST_PREVIOUS_HASH = base64.b64encode(hashlib.sha256(b"0").hexdigest().encode("ascii")).decode(
    "ascii"
)

#: How `invoice_hash` was computed, stored beside it so Phase 2's XML hash can
#: replace it without anyone mistaking one for the other.
HASH_BASIS = "canonical_json_v1"


class QrFieldTooLongError(ValueError):
    """A TLV value is at most 255 bytes, its length being one byte."""


def _tlv(tag: int, value: str) -> bytes:
    encoded = value.encode("utf-8")
    if len(encoded) > 255:
        raise QrFieldTooLongError(f"QR field {tag} is {len(encoded)} bytes; the limit is 255.")
    return bytes([tag, len(encoded)]) + encoded


def zatca_timestamp(moment: datetime) -> str:
    """UTC, to the second, with a Z: the form ZATCA's samples use."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def amount_text(amount: Decimal) -> str:
    return f"{amount:.2f}"


def phase1_qr(
    *,
    seller_name: str,
    vat_number: str,
    issued_at: datetime,
    total_with_vat: Decimal,
    vat_total: Decimal,
) -> str:
    """The base64 TLV payload a simplified tax invoice's QR code encodes."""
    payload = b"".join(
        (
            _tlv(1, seller_name),
            _tlv(2, vat_number),
            _tlv(3, zatca_timestamp(issued_at)),
            _tlv(4, amount_text(total_with_vat)),
            _tlv(5, amount_text(vat_total)),
        )
    )
    return base64.b64encode(payload).decode("ascii")


def decode_qr(value: str) -> dict[int, str]:
    """The fields back out of a QR payload, for tests and support."""
    raw = base64.b64decode(value)
    fields: dict[int, str] = {}
    index = 0
    while index < len(raw):
        tag, length = raw[index], raw[index + 1]
        fields[tag] = raw[index + 2 : index + 2 + length].decode("utf-8")
        index += 2 + length
    return fields


def invoice_hash(document: dict[str, Any]) -> str:
    """SHA-256 of the invoice's canonical JSON, base64: Phase 1's chain link.

    Canonical means sorted keys, no whitespace, and amounts as fixed-point
    strings, so the same invoice hashes the same on any machine, forever.
    """
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"), default=str)
    return base64.b64encode(hashlib.sha256(canonical.encode("utf-8")).digest()).decode("ascii")


def document_number(prefix: str, counter: int) -> str:
    """The number printed on the invoice: `INV-000042`."""
    return f"{prefix}-{counter:06d}"


__all__ = [
    "FIRST_PREVIOUS_HASH",
    "HASH_BASIS",
    "QrFieldTooLongError",
    "amount_text",
    "decode_qr",
    "document_number",
    "invoice_hash",
    "phase1_qr",
    "zatca_timestamp",
]

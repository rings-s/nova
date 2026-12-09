"""knowledge · DOMAIN layer — what is indexed, who may read it, how text is cut.

Pure functions; no I/O. The ORM rows are the entities.

Two rules carry the module:

- **Numbers never come from here.** Revenue, prices, hours and counts are SQL
  rows, read by the other modules' services. The knowledge base holds free
  text the rows do not: an owner's FAQ, descriptions, review comments.
- **Each chunk has an audience.** A customer agent searches only `public`
  text (what the storefront already shows, and the FAQ the owner wrote for
  customers). `staff` text, review comments today, is read only by staff
  agents: the review form tells a customer only the venue's staff see it.
"""

import hashlib
import re
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from app.core.exceptions import ValidationDomainError

#: Longest FAQ or policy document an owner may save.
MAX_DOCUMENT_CHARS = 20_000
#: A chunk is about a paragraph: enough to answer from, small enough that its
#: vector means one thing.
MAX_CHUNK_CHARS = 700
#: Chunks handed to the model per search.
MAX_HITS = 4


class KnowledgeSourceKind(StrEnum):
    FAQ = "faq"
    BUSINESS_DESCRIPTION = "business_description"
    SERVICE_DESCRIPTION = "service_description"
    REVIEW = "review"


class KnowledgeAudience(StrEnum):
    PUBLIC = "public"
    STAFF = "staff"


AUDIENCE_OF: dict[KnowledgeSourceKind, KnowledgeAudience] = {
    KnowledgeSourceKind.FAQ: KnowledgeAudience.PUBLIC,
    KnowledgeSourceKind.BUSINESS_DESCRIPTION: KnowledgeAudience.PUBLIC,
    KnowledgeSourceKind.SERVICE_DESCRIPTION: KnowledgeAudience.PUBLIC,
    KnowledgeSourceKind.REVIEW: KnowledgeAudience.STAFF,
}


def readable_by(audience: KnowledgeAudience) -> frozenset[KnowledgeAudience]:
    """What a reader of this audience may see: staff see everything."""
    if audience is KnowledgeAudience.STAFF:
        return frozenset(KnowledgeAudience)
    return frozenset({KnowledgeAudience.PUBLIC})


@dataclass(frozen=True)
class SourceText:
    """One record's text, as it should be indexed now."""

    kind: KnowledgeSourceKind
    source_id: UUID
    business_id: UUID
    title: str
    text: str

    @property
    def audience(self) -> KnowledgeAudience:
        return AUDIENCE_OF[self.kind]


@dataclass(frozen=True)
class Chunk:
    index: int
    content: str
    content_hash: str


@dataclass(frozen=True)
class KnowledgeHit:
    kind: KnowledgeSourceKind
    source_id: UUID
    title: str
    content: str
    #: Cosine distance: 0 is the same meaning, 2 the opposite.
    distance: float


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _normalise(text: str) -> str:
    lines = [" ".join(line.split()) for line in text.replace("\r\n", "\n").split("\n")]
    return "\n".join(lines).strip()


_SENTENCE_END = re.compile(r"(?<=[.!?؟])\s+")


def chunk_text(text: str, *, max_chars: int = MAX_CHUNK_CHARS) -> list[Chunk]:
    """Paragraphs, joined while they fit, split by sentence when one does not.

    A paragraph is the unit an FAQ is written in ("Parking: ..."), so it is
    kept whole where it fits; a sentence is never cut, unless one sentence is
    itself longer than a chunk.
    """
    pieces: list[str] = []
    for paragraph in re.split(r"\n\s*\n", _normalise(text)):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) <= max_chars:
            pieces.append(paragraph)
            continue
        for sentence in _SENTENCE_END.split(paragraph):
            while len(sentence) > max_chars:
                pieces.append(sentence[:max_chars])
                sentence = sentence[max_chars:]
            if sentence.strip():
                pieces.append(sentence.strip())

    chunks: list[str] = []
    for piece in pieces:
        if chunks and len(chunks[-1]) + 2 + len(piece) <= max_chars:
            chunks[-1] = f"{chunks[-1]}\n\n{piece}"
        else:
            chunks.append(piece)
    return [Chunk(index=i, content=c, content_hash=content_hash(c)) for i, c in enumerate(chunks)]


def validate_document(text: str) -> str:
    cleaned = _normalise(text)
    if len(cleaned) > MAX_DOCUMENT_CHARS:
        raise ValidationDomainError(
            f"The document is {len(cleaned)} characters; the most is {MAX_DOCUMENT_CHARS}."
        )
    return cleaned

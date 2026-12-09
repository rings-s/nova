"""knowledge · pure domain: chunking, audiences, documents. No database."""

import pytest

from app.core.exceptions import ValidationDomainError
from app.modules.knowledge.domain import (
    AUDIENCE_OF,
    MAX_DOCUMENT_CHARS,
    KnowledgeAudience,
    KnowledgeSourceKind,
    chunk_text,
    readable_by,
    validate_document,
)


def test_short_paragraphs_share_a_chunk_and_a_long_one_is_split_by_sentence():
    faq = "Parking: free, behind the building.\n\nPrayer: we close for 20 minutes."
    [chunk] = chunk_text(faq, max_chars=200)
    assert "Parking" in chunk.content and "Prayer" in chunk.content

    long = " ".join(f"Sentence number {i} is here." for i in range(40))
    chunks = chunk_text(long, max_chars=120)
    assert len(chunks) > 1
    assert all(len(c.content) <= 120 for c in chunks)
    # No sentence is cut: each chunk ends at a full stop.
    assert all(c.content.endswith(".") for c in chunks)
    assert [c.index for c in chunks] == list(range(len(chunks)))


def test_the_same_text_hashes_the_same_so_it_is_not_embedded_twice():
    assert (
        chunk_text("Parking: free.")[0].content_hash
        == chunk_text("Parking:  free.")[0].content_hash
    )
    assert (
        chunk_text("Parking: free.")[0].content_hash != chunk_text("Parking: paid.")[0].content_hash
    )


def test_empty_text_has_no_chunks():
    assert chunk_text("   \n\n ") == []


def test_arabic_is_chunked_by_its_own_sentence_marks():
    text = "هل يوجد موقف؟ نعم، خلف المبنى. " * 30
    chunks = chunk_text(text, max_chars=100)
    assert len(chunks) > 1
    assert all(len(c.content) <= 100 for c in chunks)


def test_customers_read_public_text_only_and_staff_read_everything():
    assert readable_by(KnowledgeAudience.PUBLIC) == {KnowledgeAudience.PUBLIC}
    assert readable_by(KnowledgeAudience.STAFF) == set(KnowledgeAudience)
    # The review form tells a customer only the venue's staff see the comment.
    assert AUDIENCE_OF[KnowledgeSourceKind.REVIEW] is KnowledgeAudience.STAFF
    assert AUDIENCE_OF[KnowledgeSourceKind.FAQ] is KnowledgeAudience.PUBLIC
    assert set(AUDIENCE_OF) == set(KnowledgeSourceKind)


def test_a_document_has_a_length_limit():
    assert validate_document("  Parking:   free.  ") == "Parking: free."
    with pytest.raises(ValidationDomainError):
        validate_document("x" * (MAX_DOCUMENT_CHARS + 1))

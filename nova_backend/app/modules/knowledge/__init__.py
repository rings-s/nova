"""Bounded context: KNOWLEDGE — vector search over a business's free text (ADR-0020).

Aggregates      KnowledgeDocument (the owner's FAQ), KnowledgeChunk (indexed text)
Tables          knowledge_documents, knowledge_chunks (pgvector)
Depends on      catalog (descriptions), review (comments)
Status          implemented

The agents read every number (revenue, prices, hours, counts) from SQL
rows through the owning modules' services: exact, and grounded. What rows
cannot answer is free text: an owner's FAQ ("is there parking?"), service
descriptions, what reviewers wrote. That text is chunked, embedded by the
`embed` model server, and stored here with a pgvector column, under the same
forced RLS as every tenant table. `search` returns the nearest chunks of one
business that the reader may see: customer agents see public text only,
staff agents review comments too.

The index follows the records: `reindex_knowledge` (worker, every few
minutes) embeds new and changed text, skips unchanged text by hash, and drops
text whose record is gone. Saving the FAQ indexes it at once when it can.

Domain style: PURE FUNCTIONS (chunking, audiences). The ORM rows are the entities.

Public surface — what other modules may import:
    from app.modules.knowledge.service import KnowledgeService
    from app.modules.knowledge.domain import KnowledgeAudience, KnowledgeHit, KnowledgeSourceKind

Internal — do not import from other modules:
    models.py, repository.py, dependencies.py, router.py
"""

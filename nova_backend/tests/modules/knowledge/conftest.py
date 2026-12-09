"""The fake embedder's distances are coarser than the real model's: a word
shared in a paragraph of twenty is far, by the live 0.22. Searches here use a
loose cut-off, still below the 1.0 of texts sharing no word at all."""

import pytest

from app.core.config import get_settings


@pytest.fixture(autouse=True)
def loose_search(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "knowledge_max_distance", 0.95)
    monkeypatch.setattr(settings, "knowledge_relative_margin", 0.5)

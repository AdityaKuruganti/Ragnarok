"""Retrieval layer: hybrid (dense + BM25 sparse, RRF) search over the ingested chunks."""
from .index import build, search, search_excluded, backend  # noqa: F401

"""Every GraphQL document Specwalk may send; both transports refuse any other (ADR 0036)."""

from types import MappingProxyType

from specwalk import collect, corpus, identities, listing, protocol_timestamps, search, text

REGISTRY = MappingProxyType(
    {
        "collect._DISCUSSION_QUERY": collect._DISCUSSION_QUERY,
        "collect._REPLIES_QUERY": collect._REPLIES_QUERY,
        "corpus._HEAD_QUERY": corpus._HEAD_QUERY,
        "corpus._HISTORY_QUERY": corpus._HISTORY_QUERY,
        "corpus._OBJECT_QUERY": corpus._OBJECT_QUERY,
        "identities._CATEGORIES_QUERY": identities._CATEGORIES_QUERY,
        "identities._OWNER_QUERY": identities._OWNER_QUERY,
        "listing._CATEGORY_QUERY": listing._CATEGORY_QUERY,
        "listing._LISTING_QUERY": listing._LISTING_QUERY,
        "listing._PROBE_QUERY": listing._PROBE_QUERY,
        "protocol_timestamps._COMMENTS_QUERY": protocol_timestamps._COMMENTS_QUERY,
        "search._SEARCH_QUERY": search._SEARCH_QUERY,
        "text._TEXT_QUERY": text._TEXT_QUERY,
    }
)
DOCUMENTS = frozenset(REGISTRY.values())

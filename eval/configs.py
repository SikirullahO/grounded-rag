from app.retrieval.search import RetrievalMode

# Overrides applied on top of the application's settings for each named experiment.
# "baseline" mirrors the original project's retrieval: dense vector search, top 5,
# no query rewriting or HyDE (implemented there but never called), no relevance gate.
EXPERIMENTS: dict[str, dict] = {
    "baseline": {
        "mode": RetrievalMode.DENSE,
        "top_k": 5,
        "use_query_rewrite": False,
        "use_hyde": False,
        "min_relevance": 0.0,
    },
    "dense-rewrite": {
        "mode": RetrievalMode.DENSE,
        "top_k": 5,
        "use_query_rewrite": True,
        "use_hyde": False,
        "min_relevance": 0.0,
    },
    "keyword": {
        "mode": RetrievalMode.KEYWORD,
        "top_k": 5,
        "use_query_rewrite": False,
        "use_hyde": False,
        "min_relevance": 0.0,
    },
    "hybrid": {
        "mode": RetrievalMode.HYBRID,
        "top_k": 5,
        "use_query_rewrite": False,
        "use_hyde": False,
        "min_relevance": 0.0,
    },
    "hybrid-rewrite": {
        "mode": RetrievalMode.HYBRID,
        "top_k": 5,
        "use_query_rewrite": True,
        "use_hyde": False,
        "min_relevance": 0.0,
    },
    "hybrid-rewrite-hyde": {
        "mode": RetrievalMode.HYBRID,
        "top_k": 5,
        "use_query_rewrite": True,
        "use_hyde": True,
        "min_relevance": 0.0,
    },
}

"""CI/CD change-control evidence RAG (demo).

Ingest path:  sources -> masking -> linking (evidence graph) -> chunking -> embeddings -> index
Query path:   auth -> question -> retrieve (entitlement + hybrid + rerank) -> evidence -> checks -> answer
"""

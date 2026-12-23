---
name: rag-and-vector-retrieval-tuning
description: Design, debug, and benchmark Retrieval-Augmented Generation (RAG) and hybrid search pipelines across chunking, dense/BM25 retrieval, metadata filtering, reranking, and context assembly. Use whenever building or tuning a RAG pipeline, fixing irrelevant or missed retrieved chunks, choosing chunk sizes and overlap, implementing Reciprocal Rank Fusion (RRF) or cross-encoder reranking, preventing permission/tenant leaks in vector queries, or measuring Recall@K, MRR, and NDCG@K.
---

# RAG and Vector Retrieval Tuning

Improve RAG answer quality by diagnosing and fixing retrieval precision, recall, and tenant isolation before tweaking generation prompts.

## Core Principles

1. **Retrieval failure causes most "hallucinations"**: If the right evidence never reaches the prompt, even the best LLM guesses or refuses. Separate retrieval quality (did the relevant chunk appear in top-K?) from generation quality (did the model stay faithful to retrieved context?).
2. **Dense embeddings alone miss exact identifiers**: Semantic vectors struggle with SKUs, error codes (`ERR_SSL_004`), function names, and acronyms. Combining dense vector search with lexical BM25/keyword search via Reciprocal Rank Fusion (RRF) reliably boosts recall.
3. **Enforce access control inside the vector query, never post-filter**: Filtering permissions *after* retrieving top-K shrinks result counts unpredictably or leaks restricted document titles. Push tenant, role, and visibility filters directly into the index metadata predicate.

## Workflow

### Step 1: Benchmark Baseline Retrieval Quality

Before changing chunking or embedding models, build a small labeled eval set (`queries.jsonl`) with `query`, `relevant_ids`, and `retrieved_ids` (ordered top-K), and run the bundled evaluator:

```bash
python3 scripts/eval_retrieval.py eval_results.jsonl --k 5 10
```

Track **Recall@K**, **MRR** (Mean Reciprocal Rank), and **NDCG@K** across iterations so every change is measured against a fixed test set instead of vibes.

### Step 2: Choose Structure-Aware Chunking

Avoid arbitrary fixed-character splitting that cuts tables, code blocks, or headings in half:

- **Split on document structure first**: Use Markdown headers, HTML sections, AST boundaries (for code), or PDF layout blocks before falling back to token limits.
- **Target task-matched chunk sizes**:
  - **Factoid / Q&A / API docs**: `250–450` tokens with `10–15%` overlap.
  - **Long-form reasoning / policy / contracts**: `500–900` tokens, or index small **child chunks** for matching and return the **parent section** (small-to-big retrieval) so the LLM sees full context.
- **Prepend breadcrumb metadata to each chunk**: Store and embed `document_title > section_heading` with the chunk body so pronoun-heavy paragraphs ("It restarts automatically...") remain self-contained.

### Step 3: Implement Hybrid Retrieval and Reciprocal Rank Fusion (RRF)

Fetch candidates from both dense vector search and sparse/BM25 search (e.g., top 30–50 from each), apply mandatory metadata filters (`tenant_id`, `acl_groups`, `updated_at`), and fuse rankings with RRF (`k=60` prevents top-1 dominance):

```python
from collections import defaultdict

def reciprocal_rank_fusion(
    ranked_lists: list[list[str]], k: int = 60, top_n: int = 20
) -> list[tuple[str, float]]:
    scores: dict[str, float] = defaultdict(float)
    for result_list in ranked_lists:
        for rank, doc_id in enumerate(result_list, start=1):
            scores[doc_id] += 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: item[1], reverse=True)[:top_n]
```

### Step 4: Rerank and Pack the Context Window

- **Cross-encoder reranking**: Rerank the fused top `20–50` candidates down to the final `5–8` chunks using a cross-encoder or reranker API. Bi-encoders encode query and chunk separately; cross-encoders attend across query + chunk tokens jointly for much higher precision.
- **Deduplicate near-identical overlapping chunks**: Merge adjacent or >80%-overlapping chunks from the same document so you do not waste context budget repeating one paragraph.
- **Place highest-signal chunks at edges or with explicit citations**: Avoid dumping 20 noisy chunks into the prompt; attach `[doc_id | section | updated_at]` tags so the model cites exact sources and respects document recency.

### Step 5: Harden Ingestion and Index Freshness

- **Content-hash deduplication and tombstones**: Hash each source document/chunk; on re-ingestion, delete stale chunks belonging to updated or deleted source IDs so outdated policies never linger in top-K.
- **Query rewriting only when needed**: For multi-turn chat, resolve coreferences ("How do I configure *that*?") into a standalone search query before embedding, while keeping the raw user query visible if exact keywords matter.

## Verification Checklist

- [ ] **Baseline metrics recorded**: `scripts/eval_retrieval.py` reports Recall@5, MRR, and NDCG@10 before and after tuning.
- [ ] **Tenant & ACL isolation verified**: Queries run with user A's filter never return or count documents restricted to user B, even when semantic similarity is 1.0.
- [ ] **Exact-match queries succeed**: Searching exact error codes, IDs, or symbol names retrieves the target chunk in top-5 via hybrid BM25 + dense fusion.
- [ ] **Stale chunk cleanup tested**: Updating or deleting a source document removes its superseded chunks from the vector index.
- [ ] **Latency budget met**: End-to-end retrieval + reranking fits within target P95 SLO (typically <300–600ms before LLM streaming starts).

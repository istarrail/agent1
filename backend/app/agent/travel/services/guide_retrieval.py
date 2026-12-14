"""Dense retrieval, BM25 fusion, and passage reranking for the guide corpus."""

import math
import re
import unicodedata
from collections import Counter

from langchain_core.documents import Document

from app.agent.travel.services.rag_evidence import MISS_THRESHOLD, filter_hits


STRATEGIES = ("dense", "hybrid", "hybrid_rerank")
DEFAULT_STRATEGY = "dense"
TOP_K = 5
FUSION_DEPTH = 12
RRF_K = 60


def terms(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    for word in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", normalized):
        if "\u3400" <= word[0] <= "\u9fff":
            yield from (word[i:i + 2] for i in range(len(word) - 1))
        else:
            yield word


class GuideRetriever:
    def __init__(self, search, collection):
        self.search = search
        self.collection = collection
        self.index = None

    def _bm25(self):
        if self.index is None:
            rows = self.collection.get(include=["documents", "metadatas"])
            self.index = BM25([
                Document(page_content=content, metadata={**(metadata or {}), "chunk_id": key})
                for key, content, metadata in zip(rows["ids"], rows["documents"], rows["metadatas"], strict=True)
                if content and metadata and metadata.get("doc_id") and metadata.get("source")
            ])
        return self.index

    def retrieve(self, query, strategy=DEFAULT_STRATEGY):
        if strategy == "dense":
            return filter_hits(self.search(query, TOP_K))
        if strategy not in STRATEGIES:
            raise ValueError(f"Unknown guide retrieval strategy: {strategy}")
        dense = [doc for doc, distance in self.search(query, FUSION_DEPTH)
                 if distance <= MISS_THRESHOLD and doc.metadata.get("chunk_id")]
        index = self._bm25()
        lexical = index.rank(query)[:FUSION_DEPTH]
        docs, scores = {}, Counter()
        for ranking in (dense, lexical):
            for rank, doc in enumerate(ranking, 1):
                key = doc.metadata["chunk_id"]
                docs[key] = doc
                scores[key] += 1 / (RRF_K + rank)
        candidates = sorted(docs, key=lambda key: (-scores[key], key))[:FUSION_DEPTH]
        if strategy == "hybrid_rerank":
            candidates.sort(key=lambda key: (
                -index.line_match(query, docs[key]),
                -scores[key],
                key,
            ))
        return filter_hits((docs[key], 0.0) for key in candidates[:TOP_K])


class BM25:
    def __init__(self, documents):
        self.documents = documents
        self.counts = [
            Counter(terms(f"{doc.metadata.get('title', '')}\n{doc.page_content}")) for doc in documents
        ]
        frequencies = Counter(term for counts in self.counts for term in counts)
        self.idf = {
            term: math.log1p((len(documents) - count + 0.5) / (count + 0.5))
            for term, count in frequencies.items()
        }
        self.lengths = [sum(counts.values()) for counts in self.counts]
        self.average_length = max(1, sum(self.lengths) / max(1, len(documents)))

    def rank(self, query):
        query_terms = set(terms(query)) & self.idf.keys()
        scored = []
        for doc, counts, length in zip(self.documents, self.counts, self.lengths, strict=True):
            norm = 1.2 * (0.25 + 0.75 * length / self.average_length)
            overlap = sorted(query_terms & counts.keys())
            if len(overlap) >= 2:
                score = sum(self.idf[t] * counts[t] * 2.2 / (counts[t] + norm) for t in overlap)
                scored.append((score, doc))
        scored.sort(key=lambda hit: (-hit[0], hit[1].metadata["chunk_id"]))
        return [doc for _, doc in scored]

    def line_match(self, query, doc):
        query_terms = set(terms(query)) & self.idf.keys()
        city = doc.metadata.get("city")
        city_match = 1.5 if city and city in query else 1
        return city_match * max(
            (sum(self.idf[term] for term in sorted(query_terms.intersection(terms(line))))
             for line in doc.page_content.splitlines()),
            default=0,
        )

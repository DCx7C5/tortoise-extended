"""Expressions for tortoise_extended: filters, criteria, CTEs."""

from tortoise_extended.expressions.decay import (
    decay_score,
    recency_score,
)
from tortoise_extended.expressions.distinct_on import distinct_on
from tortoise_extended.expressions.fusion import (
    diversity_rerank,
    ranking_from_hits,
    reciprocal_rank_fusion,
    scores_from_hybrid_rows,
    weighted_score_fusion,
)
from tortoise_extended.expressions.graph_filters import (
    CosineDistance,
    HammingDistance,
    InnerProduct,
    JaccardDistance,
    L1Distance,
    L2Distance,
)
from tortoise_extended.expressions.graph_traversal import (
    NeighborNode,
    TraversalNode,
)
from tortoise_extended.expressions.ltree_filters import (
    LTreeAncestorOf,
    LTreeDescendantOf,
    LTreeLtxtqueryMatch,
    LTreeMatch,
    LTreeStrictAncestorOf,
    LTreeStrictDescendantOf,
    LTreeStrictMatch,
)
from tortoise_extended.expressions.ltree_functions import (
    lca,
    ltree2text,
    nlevel,
    subltree,
    subpath,
    text2ltree,
)
from tortoise_extended.expressions.pgcrypto import (
    Digest,
    DigestHex,
    HMACDigest,
)
from tortoise_extended.expressions.recursive_cte import RecursiveCTE
from tortoise_extended.expressions.trigram import (
    show_trgm,
    similarity,
    strict_word_similarity,
    word_similarity,
)
from tortoise_extended.expressions.trigram_filters import (
    SimilarityDistance,
    StrictWordSimilarity,
    StrictWordSimilarityDistance,
    StrictWordSimilarityDistanceCommutator,
    TrigramSimilarity,
    WordSimilarity,
    WordSimilarityCommutator,
    WordSimilarityDistance,
    WordSimilarityDistanceCommutator,
    get_trigram_filters,
)
from tortoise_extended.expressions.windows import (
    avg_over,
    count_over,
    dense_rank,
    max_over,
    min_over,
    ntile,
    rank,
    row_number,
    sum_over,
)

__all__ = [
    "CosineDistance",
    "Digest",
    "DigestHex",
    "HMACDigest",
    "HammingDistance",
    "InnerProduct",
    "JaccardDistance",
    "L1Distance",
    "L2Distance",
    "LTreeAncestorOf",
    "LTreeDescendantOf",
    "LTreeLtxtqueryMatch",
    "LTreeMatch",
    "LTreeStrictAncestorOf",
    "LTreeStrictDescendantOf",
    "LTreeStrictMatch",
    "NeighborNode",
    "RecursiveCTE",
    "SimilarityDistance",
    "StrictWordSimilarity",
    "StrictWordSimilarityDistance",
    "StrictWordSimilarityDistanceCommutator",
    "TraversalNode",
    "TrigramSimilarity",
    "WordSimilarity",
    "WordSimilarityCommutator",
    "WordSimilarityDistance",
    "WordSimilarityDistanceCommutator",
    "avg_over",
    "count_over",
    "decay_score",
    "dense_rank",
    "distinct_on",
    "diversity_rerank",
    "get_trigram_filters",
    "lca",
    "ltree2text",
    "max_over",
    "min_over",
    "nlevel",
    "ntile",
    "rank",
    "ranking_from_hits",
    "recency_score",
    "reciprocal_rank_fusion",
    "row_number",
    "scores_from_hybrid_rows",
    "show_trgm",
    "similarity",
    "strict_word_similarity",
    "subltree",
    "subpath",
    "sum_over",
    "text2ltree",
    "weighted_score_fusion",
    "word_similarity",
]

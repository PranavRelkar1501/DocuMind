"""Reciprocal Rank Fusion: merge ranked lists from different searches.

Vector search scores (cosine similarity) and keyword scores (ts_rank) are on
different scales, so adding them is meaningless. RRF ignores the scores and
uses only each result's *rank* in each list:

    score(d) = sum over lists of 1 / (k + rank of d in that list)

A chunk found by both searches beats one found by only one; k (60, the value
from the original paper) stops a single first place from dominating.
"""

from collections.abc import Sequence

RRF_K = 60


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[str]], k: int = RRF_K
) -> list[tuple[str, float]]:
    """ids ranked best-first in each list -> (id, fused score), best first."""
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))

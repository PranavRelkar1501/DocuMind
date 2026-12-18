"""Pure logic: chunking, rank fusion, citations."""

import itertools

from documind.domain.chunking import chunk_markdown
from documind.domain.fusion import reciprocal_rank_fusion
from documind.domain.models import Hit
from documind.domain.prompt import build_user_prompt, cited_hits


def test_chunks_follow_headings_and_keep_the_path() -> None:
    body = "Intro text.\n\n# Setup\n\nInstall it.\n\n## Docker\n\nRun compose.\n\n# Usage\n\nCall the API."
    chunks = chunk_markdown("Guide", body)
    assert [c.heading for c in chunks] == [
        "Guide",
        "Guide > Setup",
        "Guide > Setup > Docker",
        "Guide > Usage",
    ]
    assert chunks[2].embedding_text().startswith("Guide > Setup > Docker\n\nRun compose.")
    assert [c.ordinal for c in chunks] == [0, 1, 2, 3]


def test_code_blocks_are_not_split_and_hashes_inside_are_not_headings() -> None:
    code = "```bash\n# not a heading\n\necho one\n\necho two\n```"
    chunks = chunk_markdown("T", f"# Run\n\n{code}")
    assert len(chunks) == 1
    assert chunks[0].heading == "T > Run"
    assert chunks[0].text == code


def test_long_sections_are_packed_with_overlap_and_size_limit() -> None:
    paragraphs = [f"Paragraph {i} " + "word " * 40 for i in range(10)]
    chunks = chunk_markdown("T", "\n\n".join(paragraphs), max_chars=600)
    assert len(chunks) > 1
    assert all(len(c.text) <= 600 for c in chunks)
    # The last paragraph of one chunk opens the next, so nothing falls in a gap.
    for first, second in itertools.pairwise(chunks):
        assert second.text.startswith(first.text.split("\n\n")[-1])


def test_a_huge_paragraph_is_split_at_sentences() -> None:
    paragraph = " ".join(f"Sentence number {i} is here." for i in range(100))
    chunks = chunk_markdown("T", paragraph, max_chars=300)
    assert all(len(c.text) <= 300 for c in chunks)
    assert all(c.text.endswith(".") for c in chunks)


def test_empty_body_still_indexes_the_title() -> None:
    assert [c.text for c in chunk_markdown("Only a title", "")] == ["Only a title"]


def test_rrf_rewards_agreement_between_searches() -> None:
    # "b" is only second in each list, but found by both: it beats "a" and "c",
    # each first in one list and absent from the other.
    fused = reciprocal_rank_fusion([["a", "b"], ["c", "b"]])
    assert [item for item, _ in fused] == ["b", "a", "c"]
    assert fused[0][1] == 2 / 62


def _hit(n: int) -> Hit:
    return Hit(str(n), "s", f"doc-{n}", f"Doc {n}", "h", f"text {n}", "", 0.0)


def test_citations_are_parsed_in_order_and_invented_numbers_dropped() -> None:
    hits = [_hit(1), _hit(2), _hit(3)]
    answer = "First [2]. Second [1][2]. Bogus [7]. Zero [0]."
    assert [h.slug for h in cited_hits(answer, hits)] == ["doc-2", "doc-1"]


def test_prompt_numbers_sources() -> None:
    prompt = build_user_prompt("why?", [_hit(1), _hit(2)])
    assert "[1] Doc 1 (h)\ntext 1" in prompt
    assert prompt.endswith("Question: why?")

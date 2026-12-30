"""The answer eval's grader (evals/run_answers.py): a grader with a bug gives
confident wrong numbers, so it is tested like product code."""

from evals.run_answers import grade_answerable, grade_refusal, numbers, sentences

from documind.domain.models import Answer, Hit, Usage


def hit(slug: str, text: str, title: str = "ADR") -> Hit:
    return Hit(f"{slug}#1", "aegisscale", slug, title, "Decision", text, "", 1.0, 0.8)


SCALING = hit("0005-scaling-policy", "Scale-in waits 3 minutes after the last change.")
OTHER = hit("readme", "The flash sale runs every 5 minutes.")


def answer(text: str, *cited: Hit) -> Answer:
    return Answer(text, list(cited), answered=True, usage=Usage(100, 20))


def test_sentences_skip_lead_ins_and_fragments_and_keep_trailing_citations() -> None:
    text = "It avoids flapping in two ways:\n- Scale-in waits 3 minutes [1].\n- Fast scale-out [1].\nShort."
    assert sentences(text) == [
        "Scale-in waits 3 minutes [1]."
    ]  # "Fast scale-out [1]." is < 4 words


def test_numbers_ignore_citation_markers() -> None:
    assert numbers("Scale-in waits 3 minutes [1][2], up to 10 replicas.") == {"3", "10"}


def test_a_faithful_answer_passes_every_check() -> None:
    g = grade_answerable(
        "How is flapping avoided?",
        ["0005-scaling-policy"],
        answer("Scale-in waits 3 minutes after the last change [1].", SCALING),
        [SCALING, OTHER],
    )
    assert all(g.checks.values()), g.notes


def test_an_uncited_claim_is_caught() -> None:
    g = grade_answerable(
        "q",
        ["0005-scaling-policy"],
        answer("Scale-in waits 3 minutes [1]. It also restarts pods every night.", SCALING),
        [SCALING],
    )
    assert not g.checks["fully_cited"]
    assert any("restarts pods" in n for n in g.notes)


def test_a_number_not_in_the_cited_source_is_caught() -> None:
    # 3 is in the source; 7 is invented, even though the sentence is cited.
    g = grade_answerable(
        "q", ["0005-scaling-policy"], answer("Scale-in waits 7 minutes [1].", SCALING), [SCALING]
    )
    assert not g.checks["grounded"]
    assert g.checks["fully_cited"]


def test_a_number_from_an_uncited_source_does_not_count_as_grounded() -> None:
    # 5 is in OTHER, but the answer only cites SCALING.
    g = grade_answerable(
        "q",
        ["0005-scaling-policy"],
        answer("It runs every 5 minutes [1].", SCALING),
        [SCALING, OTHER],
    )
    assert not g.checks["grounded"]


def test_an_invented_citation_number_is_caught() -> None:
    g = grade_answerable(
        "q",
        ["0005-scaling-policy"],
        answer("Waits 3 minutes after a change [1][7].", SCALING),
        [SCALING],
    )
    assert not g.checks["no_invented"]


def test_citing_only_the_wrong_document_fails_right_source() -> None:
    g = grade_answerable(
        "q", ["0005-scaling-policy"], answer("The sale runs every 5 minutes [1].", OTHER), [OTHER]
    )
    assert not g.checks["right_source"]


def test_refusals() -> None:
    gated = grade_refusal("trap", "AWS region?", Answer("I don't know.", answered=False))
    assert gated.checks["refused"]
    assert not gated.llm_called
    leaked = grade_refusal("trap", "AWS region?", answer("us-east-1 [1].", OTHER))
    assert not leaked.checks["refused"]

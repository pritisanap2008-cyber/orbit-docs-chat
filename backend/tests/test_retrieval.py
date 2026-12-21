from app import retrieval


def hit(text, score):
    return {"text": text, "source": "f.pdf", "page": 1, "score": score}


def test_terms_drop_stop_words_and_fold_plurals():
    assert retrieval.terms("What are the returns?") == {"return"}
    assert retrieval.terms("What is an IPO?") == {"ipo"}


def test_keyword_boost_rescues_an_exact_match(monkeypatch):
    candidates = [hit("Unrelated finance text %d" % i, 0.80 - i * 0.01) for i in range(10)]
    candidates.append(hit("An IPO is the first sale of shares to the public.", 0.70))
    monkeypatch.setattr(retrieval, "search", lambda user_id, query, k: [dict(h) for h in candidates][:k])

    boosted = retrieval.retrieve(1, "What is an IPO?", final_k=6, candidates=20)
    assert any("IPO" in h["text"] for h in boosted[:3])

    plain = sorted(candidates, key=lambda h: -h["score"])[:6]
    assert not any("IPO" in h["text"] for h in plain)


def test_query_with_only_stop_words_still_returns_results(monkeypatch):
    candidates = [hit("text %d" % i, 0.5) for i in range(10)]
    monkeypatch.setattr(retrieval, "search", lambda user_id, query, k: list(candidates))
    assert len(retrieval.retrieve(1, "the of and", final_k=6)) == 6


def test_result_count_never_exceeds_final_k(monkeypatch):
    candidates = [hit("alpha beta %d" % i, 0.5) for i in range(20)]
    monkeypatch.setattr(retrieval, "search", lambda user_id, query, k: list(candidates))
    assert len(retrieval.retrieve(1, "alpha", final_k=4)) == 4

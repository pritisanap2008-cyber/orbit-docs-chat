import pytest

from app import ingestion
from tests.helpers import make_docx, make_pdf

SENTENCE = "This is sentence number %d and it has some words in it."


def long_text(count=200):
    return " ".join(SENTENCE % i for i in range(count))


def test_clean_text_joins_wrapped_lines_and_keeps_paragraphs():
    raw = "Line one\nwraps here.\r\n\r\n\r\n\r\nNew   paragraph\twith   spaces."
    assert ingestion.clean_text(raw) == "Line one wraps here.\n\nNew paragraph with spaces."


def test_chunks_are_bounded_and_not_empty():
    chunks = ingestion.chunk_text(long_text())
    assert chunks
    assert all(0 < len(c) <= 1200 for c in chunks)


def test_chunks_start_and_end_on_sentence_boundaries():
    chunks = ingestion.chunk_text(long_text())
    assert all(c.startswith("This is sentence") and c.endswith(".") for c in chunks)


def test_no_sentence_is_lost():
    joined = " ".join(ingestion.chunk_text(long_text()))
    assert all((SENTENCE % i) in joined for i in range(200))


def test_consecutive_chunks_overlap_by_a_sentence():
    chunks = ingestion.chunk_text(long_text())
    for current, following in zip(chunks, chunks[1:]):
        last_sentence = current.split(". ")[-1]
        assert last_sentence in following


def test_tiny_and_empty_text():
    assert ingestion.chunk_text("Short text.") == ["Short text."]
    assert ingestion.chunk_text("") == []


def test_text_without_punctuation_is_split_and_terminates():
    blob = ingestion.chunk_text("x" * 5000)
    assert len(blob) >= 5
    assert all(len(c) <= 1200 for c in blob)
    assert sum(len(c) for c in blob) >= 5000
    assert len(ingestion.chunk_text(" ".join(["word"] * 1000))) >= 4


def test_pdf_keeps_page_numbers():
    pdf = make_pdf(["Page one talks about apples.", "Page two explains zebras.", "Page three covers budgets."])
    chunks = ingestion.ingest_bytes(pdf, "animals.pdf")
    by_page = {c["page"]: c["text"] for c in chunks}
    assert sorted(by_page) == [1, 2, 3]
    assert "zebras" in by_page[2] and "apples" in by_page[1] and "budgets" in by_page[3]
    assert all(c["source"] == "animals.pdf" for c in chunks)


def test_docx_includes_table_rows():
    data = make_docx(["Introduction paragraph."], [["Metric", "Value"], ["Quokka count", "42"]])
    text = " ".join(c["text"] for c in ingestion.ingest_bytes(data, "report.docx"))
    assert "Introduction paragraph." in text
    assert "Quokka count | 42" in text


def test_txt_ignores_undecodable_bytes():
    chunks = ingestion.ingest_bytes(b"Caf\xc3\xa9 notes \xff\xfe about IPO.", "notes.txt")
    assert chunks and "IPO" in chunks[0]["text"]


def test_unsupported_extension_is_rejected():
    with pytest.raises(ValueError):
        ingestion.ingest_bytes(b"data", "picture.png")


def test_chunk_ids_are_unique_and_labelled():
    chunks = ingestion.ingest_bytes(long_text(80).encode(), "big.txt")
    ids = [c["chunk_id"] for c in chunks]
    assert len(ids) == len(set(ids)) and len(ids) > 2
    assert ids[0] == "big.txt-p1-c0"


def test_unreadable_pdf_raises():
    with pytest.raises(Exception):
        ingestion.ingest_bytes(b"not a pdf", "broken.pdf")

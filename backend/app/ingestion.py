import io
import re
from pathlib import Path

from docx import Document
from pypdf import PdfReader

CHUNK_SIZE = 1000
OVERLAP = 200


def parse_file(data, ext):
    pages = []

    if ext == ".pdf":
        reader = PdfReader(io.BytesIO(data))
        for i, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            pages.append({"page": i, "text": text})
    elif ext == ".docx":
        doc = Document(io.BytesIO(data))
        parts = [p.text for p in doc.paragraphs]
        for table in doc.tables:
            for row in table.rows:
                cells = []
                for cell in row.cells:
                    value = cell.text.strip()
                    if value and (not cells or cells[-1] != value):
                        cells.append(value)
                if cells:
                    parts.append(" | ".join(cells))
        pages.append({"page": 1, "text": "\n\n".join(parts)})
    elif ext == ".txt":
        pages.append({"page": 1, "text": data.decode("utf-8", errors="ignore")})
    else:
        raise ValueError(f"Unsupported file type: {ext}")

    return pages


def clean_text(text):
    text = text.replace("\r", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)
    return text.strip()


def split_units(text, chunk_size, overlap):
    units = []
    for paragraph in text.split("\n\n"):
        for sentence in re.split(r"(?<=[.!?])\s+", paragraph):
            sentence = sentence.strip()
            while len(sentence) > chunk_size:
                units.append(sentence[:chunk_size])
                sentence = sentence[chunk_size - overlap:]
            if sentence:
                units.append(sentence)
    return units


def chunk_text(text, chunk_size=CHUNK_SIZE, overlap=OVERLAP):
    chunks = []
    current = []
    size = 0

    for unit in split_units(text, chunk_size, overlap):
        if current and size + len(unit) + 1 > chunk_size:
            chunks.append(" ".join(current))
            keep = []
            total = 0
            for sentence in reversed(current):
                if total + len(sentence) > overlap:
                    break
                keep.insert(0, sentence)
                total += len(sentence) + 1
            current, size = keep, total
        current.append(unit)
        size += len(unit) + 1

    if current:
        chunks.append(" ".join(current))
    return chunks


def ingest_bytes(data, filename):
    ext = Path(filename).suffix.lower()
    result = []
    for page in parse_file(data, ext):
        text = clean_text(page["text"])
        for n, chunk in enumerate(chunk_text(text)):
            result.append(
                {
                    "text": chunk,
                    "source": filename,
                    "page": page["page"],
                    "chunk_id": f"{filename}-p{page['page']}-c{n}",
                }
            )
    return result

import re

from app.vectorstore import search

STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "am", "do", "does", "did",
    "of", "in", "on", "at", "to", "for", "from", "by", "with", "about", "as", "into",
    "and", "or", "but", "if", "so", "than", "then", "that", "this", "these", "those",
    "what", "which", "who", "whom", "whose", "when", "where", "why", "how",
    "it", "its", "i", "you", "he", "she", "they", "we", "me", "my", "your", "his", "her",
    "their", "our", "can", "could", "would", "should", "will", "shall", "may", "might",
    "tell", "give", "show", "explain", "describe", "please", "any", "some", "there", "have", "has", "had",
}


def terms(text):
    found = set()
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if word in STOPWORDS:
            continue
        if len(word) > 3 and word.endswith("s"):
            word = word[:-1]
        found.add(word)
    return found


def retrieve(user_id, query, final_k=6, candidates=20, keyword_weight=0.12):
    hits = search(user_id, query, candidates)
    query_terms = terms(query)
    if not query_terms:
        return hits[:final_k]

    for hit in hits:
        matched = len(query_terms & terms(hit["text"]))
        hit["keyword"] = matched / len(query_terms)
        hit["final"] = hit["score"] + keyword_weight * hit["keyword"]

    hits.sort(key=lambda h: h["final"], reverse=True)
    return hits[:final_k]
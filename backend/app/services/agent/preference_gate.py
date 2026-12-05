"""Conservative Japanese lexical evidence gate, not a general language parser."""

import re

from app.domain.planning import Category
from app.services.places.catalog import INTEREST_TERMS, CatalogPlace, normalize

# Split only at explicit punctuation; conjunctions and quoted text remain ambiguous.
CLAUSES = re.compile(r"[、。！？!?,;；\n]+")
NEGATIVE_SUFFIX = re.compile(
    r"^(?:(?:に|へ|は|には|では|を|が|も|などは|には一切)\s*)?"
    r"(?:行か(?:ない|ず)|訪れ(?:ない|ず)|見(?:ない|ず)|"
    r"不要|除外|避け(?:る|たい)|興味(?:が)?ない|苦手|以外)"
)
EXPLICIT_ONLY = re.compile(r"他(?:の施設|の候補|は)?(?:は)?不要|他は行かない")


def narrowed_candidates(interests: str, candidates: list[CatalogPlace]) -> list[CatalogPlace]:
    """Only use explicit lexical evidence; leave unsupported requests to the model.

    The gate is opt-in. Terms in a locally negated occurrence are not positive
    evidence. If a category is both positively and negatively mentioned, avoid
    applying a hard filter for the ambiguous request.
    """
    query = normalize(interests)
    clauses = [clause.strip() for clause in CLAUSES.split(query) if clause.strip()]
    if not clauses or not candidates:
        return candidates
    # Quotations, comparisons, conditionals and alternative requests are not
    # sufficiently understood by these small rules.
    ambiguous = (
        "「",
        "」",
        "『",
        "』",
        '"',
        "もし",
        "場合",
        "よりも",
        "わけではない",
        "とは限らない",
        "ないことはない",
    )
    if any(mark in interests for mark in ambiguous):
        return candidates

    def polarity(term: str, scope: list[str]) -> tuple[bool, bool]:
        positive = negative = False
        for clause in scope:
            for match in re.finditer(re.escape(term), clause):
                if NEGATIVE_SUFFIX.match(clause[match.end() :]):
                    negative = True
                else:
                    positive = True
        return positive, negative

    # Match complete known names before interpreting generic category terms.
    # Otherwise "青葉美術館は不要" also incorrectly excludes every museum.
    positive_names: set[str] = set()
    negative_names: set[str] = set()
    known_names = {normalize(place.name) for place in candidates if len(normalize(place.name)) >= 2}
    for place in candidates:
        name = normalize(place.name)
        if name not in known_names:
            continue
        positive, negative = polarity(name, clauses)
        if positive:
            positive_names.add(place.catalog_id)
        if negative:
            negative_names.add(place.catalog_id)
    if positive_names & negative_names:
        return candidates

    category_clauses = list(clauses)
    for name in sorted(known_names, key=lambda value: (-len(value), value)):
        category_clauses = [clause.replace(name, " ") for clause in category_clauses]

    positive_categories: set[Category] = set()
    negative_categories: set[Category] = set()
    for category, terms in INTEREST_TERMS.items():
        for term in terms:
            positive, negative = polarity(normalize(term), category_clauses)
            if positive:
                positive_categories.add(category)
            if negative:
                negative_categories.add(category)
    if positive_categories & negative_categories:
        return candidates

    allowed = [
        p
        for p in candidates
        if p.catalog_id not in negative_names and p.category not in negative_categories
    ]

    # A known full name plus an explicit "nothing else" phrase is the only
    # condition where we hard restrict to named records.
    if positive_names and EXPLICIT_ONLY.search(query):
        return [p for p in allowed if p.catalog_id in positive_names]

    if positive_categories or positive_names:
        return [
            p
            for p in allowed
            if p.category in positive_categories or p.catalog_id in positive_names
        ]
    # Negative-only requests may still be useful. Do not invent a positive match.
    return allowed

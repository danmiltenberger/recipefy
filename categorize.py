"""
categorize.py - look up which grocery-store section an ingredient belongs in.

The keyword lists live in ingredient_categories.json (next to this file) so you
can teach it new ingredients without touching any code.

How a lookup works
------------------
1. Clean up the text: lowercase, strip accents, drop "(parentheticals)", digits
   and punctuation.  "Chicken breast (boneless skinless), 3" -> "chicken breast"
2. Find every keyword that appears as a whole word (plurals allowed).
3. Pick the winner:
     - the match that ENDS LAST in the text wins. English puts the head noun
       last, so "chicken broth" is a broth (Boxes and Cans), not a chicken.
     - if two matches end at the same spot, the LONGER one wins, so
       "peanut butter" (Boxes and Cans) beats "butter" (Dairy).
4. Apply modifier words ("frozen peas" -> Frozen, "fresh basil" -> Fresh).
5. Nothing matched?  The ingredient goes in "Other" so you can spot it.

Quick test from the command line:
    python categorize.py "Cream of mushroom soup, 1 can" "Buttermilk, 1 c"
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from pathlib import Path

OTHER = "Other"
DEFAULT_FILE = Path(__file__).with_name("ingredient_categories.json")


def normalize(text: str) -> str:
    """Lowercase, strip accents, and keep only plain words."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    text = re.sub(r"\([^)]*\)", " ", text)   # "(boneless skinless)" -> gone
    text = re.sub(r"[^a-z\s]", " ", text)    # digits, commas, "&", etc. -> gap
    return re.sub(r"\s+", " ", text).strip()


def _keyword_regex(keyword: str) -> re.Pattern:
    """Whole-word pattern that also accepts simple plurals (egg -> eggs,
    tomato -> tomatoes, berry -> berries)."""
    kw = normalize(keyword)
    if kw.endswith("y"):
        body, suffix = re.escape(kw[:-1]), "(?:y|ies)"
    else:
        body, suffix = re.escape(kw), "(?:e?s)?"
    return re.compile(r"(?<![a-z])" + body + suffix + r"(?![a-z])")


class Categorizer:
    def __init__(self, categories: dict[str, list[str]], modifiers: list[dict] | None = None):
        self.categories = {name: list(words) for name, words in categories.items()}
        self.modifiers = modifiers or []
        self._rules: list[tuple[re.Pattern, str, str]] = []
        self._rebuild()

    # ---- construction -------------------------------------------------------
    @classmethod
    def from_file(cls, path: Path | str = DEFAULT_FILE) -> "Categorizer":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(data["categories"], data.get("modifiers"))

    def _rebuild(self) -> None:
        self._rules = [
            (_keyword_regex(kw), normalize(kw), cat)
            for cat, words in self.categories.items()
            for kw in words
        ]

    # ---- customizing --------------------------------------------------------
    def category_names(self) -> list[str]:
        return list(self.categories)

    def canonical(self, name: str) -> str:
        """Match a category name case-insensitively; raise ValueError if unknown."""
        for known in self.categories:
            if known.lower() == name.strip().lower():
                return known
        raise ValueError(
            f"unknown category '{name}'. Choose from: {', '.join(self.categories)}")

    def add_keywords(self, extra: dict[str, list[str]], allow_new: bool = False) -> None:
        """Add keywords. Your keywords win: if one already lives in another
        category it is moved."""
        for cat, words in extra.items():
            cat = cat if allow_new and cat not in self.categories else self.canonical(cat)
            self.categories.setdefault(cat, [])
            for kw in words:
                for other_words in self.categories.values():
                    if kw in other_words:
                        other_words.remove(kw)
                self.categories[cat].append(kw)
        self._rebuild()

    # ---- lookup -------------------------------------------------------------
    def _best_match(self, text: str):
        best, best_key = None, (-1, -1)
        for pattern, kw, cat in self._rules:
            for m in pattern.finditer(text):
                key = (m.end(), len(kw))          # head noun first, then longest
                if key > best_key:
                    best, best_key = (cat, kw), key
        return best

    def lookup(self, item: str) -> tuple[str, str]:
        """Return (category, reason). Category is OTHER when nothing matches."""
        name_part = item.split(",")[0]            # "Milk, 1 c" -> "Milk"
        hit = self._best_match(normalize(name_part)) or self._best_match(normalize(item))
        cat, reason = (hit[0], f"keyword '{hit[1]}'") if hit else (OTHER, "no keyword matched")

        words = set(normalize(item).split())
        for mod in self.modifiers:
            if mod["word"] in words and ("only_from" not in mod or cat in mod["only_from"]):
                return mod["category"], f"modifier '{mod['word']}'"
        return cat, reason


if __name__ == "__main__":
    cat = Categorizer.from_file()
    for text in sys.argv[1:] or ["Buttermilk, 1 c", "Chicken broth, 2 c", "Peanut butter, 1 jar"]:
        print(f"{text!r:45} -> {cat.lookup(text)[0]:15} ({cat.lookup(text)[1]})")
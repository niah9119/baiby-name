"""Fetch what English Wiktionary says about the origin of a given name.

Wiktionary text is licensed CC BY-SA 4.0: anything adapted from it needs attribution and
the same licence, so every page keeps a permanent link to the revision that was read.

One page holds every word with that spelling in every language. Only senses that
Wiktionary itself labels "given name" are used; surnames, places and ordinary words with
the same spelling are ignored.

Entries in our five languages often stop at "From Old Norse Sigríðr" or "Contraction of
Elisabeth". The meaning is then in the entry of that name, sometimes a few links away, so the
links are followed until one gives it.
"""

import json
import os
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .config import OUTPUT_DIR

API_URL = "https://en.wiktionary.org/w/api.php"
LICENCE = "CC BY-SA 4.0"
RAW_DIR = OUTPUT_DIR.parent / "wiktionary" / "raw"

# Wikimedia asks automated clients to identify themselves. Deliberately generic: set the
# variable to add contact details rather than committing anyone's address here.
USER_AGENT = os.environ.get("WIKIMEDIA_USER_AGENT", "given-name-etymology-import/0.1")
# Wiktionary answered 429 after 15-20 requests a minute when this was written (2026-12-13).
REQUEST_INTERVAL_SECONDS = 4.0

# The languages of the five countries. The same spelling can be an unrelated name in
# another language, so other sections are not evidence about the name our users see.
LANGUAGES = (
    "English",
    "Swedish",
    "Danish",
    "Norwegian",
    "Norwegian Bokmål",
    "Norwegian Nynorsk",
)

_HEADING = re.compile(r"^(={2,6})\s*(.+?)\s*\1$")
_GIVEN_NAME = re.compile(r"\bgiven names?\b", re.IGNORECASE)
# "A surname transferred from the given name." defines a surname.
_SURNAME = re.compile(r"^(?:\([^)]*\)\s*)?(?:an?\s+)?(?:[\w-]+\s+){0,2}surname\b", re.IGNORECASE)
_PLACEHOLDER = re.compile(r"\(This etymology is missing or incomplete\.[^)]*\)")
# A sentence the editors themselves doubt: "... . (Can this(+) etymology be sourced?)".
_DOUBTED = re.compile(r"[^.]*\.?\s*\(\s*Can (?:this|we)\b[^?]*\?\s*\)")
# "By folk etymology seen as a masculine form of Maria." is about a name it does not come from.
_FOLK_ETYMOLOGY = re.compile(r"\bfolk[ -]etymolog[^.]*", re.IGNORECASE)
_KEPT_HEADINGS = {"Usage notes", "Related terms", "Alternative forms"}
_NAME = r"(?!Proto-)[A-ZÅÄÖÆØÉ][\w'’-]+"
# "Zachariah, Zacharias, and Zachary"
_NAMES = (
    rf"{_NAME}(?:(?:,\s+(?:and\s+|or\s+)?|\s+and\s+|\s+or\s+){_NAME})*"
    # "from Old Norse", "form of Mary Ann": the word belongs to a longer expression.
    r"(?![\w'’-]|\s+[^\W\d_a-z])"
)
# "variant of Niklas", "equivalent to English Nicholas", "From German Niklas.",
# "a diminutive of the male given names Zachariah, Zacharias, and Zachary"
_REFERENCE = re.compile(
    r"(?:(?i:variants?|forms?|spellings?|diminutives?|feminine|masculine|equivalent|clipping"
    r"|contraction|version|abbreviation)\s+(?:of|to)|\b(?:[Ss]hort|[Nn]ickname) for|\b[Ff]rom|\b[Bb]orrowed from)\s+"
    r"(?:the\s+)?(?:(?:male|female)\s+)?(?:(?:given\s+)?names?\s+)?"
    r"(?:(?:English|Swedish|Danish|Norwegian|(?:(?:Old|Middle)\s+High\s+)?German|French|Dutch)\s+)?"
    rf"({_NAMES})"
)
# "cognate with English Laurence", "Doublet of Robert": not where the name comes from, but
# the same name in origin, so it has the same meaning.
_COGNATE = re.compile(
    r"(?:\b[Cc]ognate\s+(?:with|to|of)|(?<!Piecewise )\b[Dd]oublet\s+of)\s+"
    rf"(?:the\s+)?(?:(?:English|Swedish|Danish|Norwegian)\s+)?({_NAMES})"
)
# "from Irish," names a language, but Irish, Danish and English also have given-name pages.
_NOT_REFERENCES = set(
    "Arabic Aramaic Bible Breton Catalan Celtic Cornish Czech Danish Dutch English Faroese "
    "Finnish Frankish French Gaelic Galician German Germanic Greek Hawaiian Hebrew Hindi "
    "Hungarian Icelandic Irish Italian Japanese Latin Lithuanian Norman Norse Norwegian "
    "Persian Polish Portuguese Punjabi Romanian Russian Sami Sanskrit Scots Scottish Slavic "
    "Spanish Swedish Turkish Ukrainian Urdu Welsh Yiddish "
    "Ancient Biblical Koine Late Medieval Middle Old Roman Scandinavian".split()
)
# Wording that says where a name comes from, as opposed to "of modern usage".
_ORIGIN = re.compile(
    r"\b(from|variant of|form of|spelling of|equivalent to|diminutive of|clipping of)\b",
    re.IGNORECASE,
)

# The name in the language it comes from: "from Old Norse Sigríðr", with the heading its
# entry has on Wiktionary where that differs.
_SOURCE_LANGUAGES = {
    "Koine Greek": "Ancient Greek",
    "Byzantine Greek": "Ancient Greek",
    "Late Latin": "Latin",
    "Medieval Latin": "Latin",
    "Biblical Hebrew": "Hebrew",
} | {
    language: language
    for language in (
        "Ancient Greek", "Arabic", "Aramaic", "Dutch", "Finnish", "French", "German", "Hebrew",
        "Icelandic", "Irish", "Italian", "Latin", "Middle Low German", "Old English", "Old French", "Old High German",
        "Old Irish", "Old Norse", "Old Persian", "Old Swedish", "Persian", "Polish", "Portuguese",
        "Russian", "Sanskrit", "Scottish Gaelic", "Spanish", "Turkish", "Welsh",
    )
}  # fmt: skip
_SOURCE_NAME = re.compile(
    # Not the "German" of "Middle High German", which is another language.
    r"(?<!Old )(?<!Middle )(?<!High )(?<!Low )\b("
    + "|".join(sorted(_SOURCE_LANGUAGES, key=len, reverse=True))
    + r")\s+([^\s,.;:()\[\]“”*]+)"
)
# "given name from Welsh": the Welsh entry with the same spelling.
_FROM_LANGUAGE = re.compile(
    r"\bgiven name(?:s)? from (" + "|".join(sorted(_SOURCE_LANGUAGES, key=len, reverse=True)) + r")\b"
)
_SOURCE_DEFINITION = re.compile(
    r"\b(?:given name|nomen|praenomen|cognomen|gens|biblical|mythology)\b", re.IGNORECASE
)
# (“victory”), "entire", 'grace, beloved'; but not the apostrophes in "saints' name, its ...'s".
_MEANING = re.compile(r"""“([^”]+)”|"([^"]+)"|(?<!\w)[‘']([^‘’'“”"]{2,60})[’'](?!\w)""")
# What else Wiktionary puts in those quotes: “female given name”, “Iscah in Genesis 11:29”, or
# only another name, as in “Moses”.
_NOT_MEANING = re.compile(r"\b(?:given name|surname|family name|personal name|suffix)\b|\d|^(?-i:[A-Z])[\w-]+$", re.IGNORECASE)


@dataclass
class NameFacts:
    """The origin facts found for one spelling, and where they came from."""

    title: str
    url: str
    facts: list[str] = field(default_factory=list)
    has_origin: bool = False
    references: list[str] = field(default_factory=list)
    # (language, page title) of the names in other languages it is said to come from.
    sources: list[tuple[str, str]] = field(default_factory=list)
    # Names it is only said to be related to ("cognate with English Laurence").
    cognates: list[str] = field(default_factory=list)

    @property
    def meanings(self) -> list[str]:
        """The word meanings given in definitions and etymologies: (“victory”)."""
        return [
            meaning.strip()
            for fact in self.facts
            if re.match(r"\[[^]]+\] (?:Definition|Etymology):", fact)
            for meaning in map("".join, _MEANING.findall(fact))
            if not _NOT_MEANING.search(meaning)
        ]


def _session() -> requests.Session:
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    retry = Retry(total=4, backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504))
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


class WiktionaryClient:
    """Fetches pages at most once, pausing between real requests."""

    def __init__(
        self,
        cache_dir: Path = RAW_DIR,
        session: Optional[requests.Session] = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.cache_dir = cache_dir
        self.session = session or _session()
        self.sleep = sleep

    def page(self, title: str) -> Optional[dict]:
        """Return {title, revid, extract}, or None when Wiktionary has no such page."""
        path = self.cache_dir / f"{quote(title, safe='')}.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
        else:
            data = self._download(title)
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            temp.replace(path)

        page = data["query"]["pages"][0]
        if page.get("missing") or not page.get("extract"):
            return None
        return {
            "title": page["title"],
            "revid": page["revisions"][0]["revid"],
            "extract": page["extract"],
        }

    def _download(self, title: str) -> dict:
        self.sleep(REQUEST_INTERVAL_SECONDS)
        response = self.session.get(
            API_URL,
            params={
                "action": "query",
                "format": "json",
                "formatversion": "2",
                "prop": "extracts|revisions",
                "explaintext": "1",
                "rvprop": "ids",
                "titles": title,
            },
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()
        # MediaWiki reports errors with HTTP 200; caching one would hide the name for good.
        if "error" in data or not data.get("query", {}).get("pages"):
            raise requests.RequestException(f"Unexpected Wiktionary reply for {title!r}: {data}")
        return data


def _sections(extract: str) -> list[tuple[int, str, list[str]]]:
    """Split a plain-text page into (heading level, heading, lines)."""
    sections: list[tuple[int, str, list[str]]] = []
    for line in extract.splitlines():
        match = _HEADING.match(line.strip())
        if match:
            sections.append((len(match.group(1)), match.group(2), []))
        elif sections and line.strip():
            sections[-1][2].append(line.strip())
    return sections


def _entries(extract: str) -> list[tuple[str, list[tuple[int, str, list[str]]]]]:
    """Group sections into entries: one per language, or per numbered etymology.

    A page with "Etymology 1" and "Etymology 2" describes unrelated words, so the origin
    of one must never be attached to the other.
    """
    entries: list[tuple[str, list]] = []
    language = ""
    for level, heading, lines in _sections(extract):
        if level == 2:
            language = heading
            entries.append((language, []))
        elif re.fullmatch(r"Etymology \d+", heading):
            entries.append((language, [(level, "Etymology", lines)]))
        elif entries:
            entries[-1][1].append((level, heading, lines))
    return entries


def _is_given_name(definition: str) -> bool:
    return bool(_GIVEN_NAME.search(definition)) and not _SURNAME.match(definition)


def _permanent_link(page: dict) -> str:
    return (
        "https://en.wiktionary.org/w/index.php?title="
        f"{quote(page['title'].replace(' ', '_'))}&oldid={page['revid']}"
    )


def _page_title(word: str) -> str:
    """The title a word's page has: without the reading aids that Wiktionary only displays.

    Those are vowel points in Hebrew and Arabic, length marks in Latin and Greek, and stress
    marks in Russian. Accents that belong to the spelling, as in Sigríðr, stay.
    """
    word = re.sub("[\u0591-\u05bd\u05bf-\u05c7\u064b-\u0652\u0670]", "", word).replace("\u0671", "\u0627")
    # In Russian й the breve belongs to the letter.
    word = re.sub("(?<![\u0400-\u04ff])[\u0304\u0306]", "", unicodedata.normalize("NFD", word))
    word = re.sub("(?<=[\u0400-\u04ff])\u0301", "", word)
    return unicodedata.normalize("NFC", word)


def _source_names(etymology: str) -> list[tuple[str, str]]:
    found = []
    for match in _SOURCE_NAME.finditer(etymology):
        language, word = match.groups()
        # A lower-case word is not a name; Hebrew and Arabic have no upper case.
        if word[0].isalpha() and not word[0].islower() and word not in _NOT_REFERENCES:
            found.append((_SOURCE_LANGUAGES[language], _page_title(word)))
    return found


def _add_links(result: NameFacts, line: str) -> None:
    """Note the other names that a definition or etymology points to."""
    line = _FOLK_ETYMOLOGY.sub("", line)
    for pattern, titles in ((_REFERENCE, result.references), (_COGNATE, result.cognates)):
        for title in re.findall(_NAME, " ".join(pattern.findall(line))):
            if title not in {result.title, *titles, *_NOT_REFERENCES}:
                titles.append(title)
    result.sources += [s for s in _source_names(line) if s not in result.sources]


def extract_source_facts(page: dict, language: str) -> NameFacts:
    """What the entry for a name in its original language says about its origin.

    Only the first paragraph: later ones hold alternative theories and notes.
    """
    result = NameFacts(title=page["title"], url=_permanent_link(page))
    for entry_language, sections in _entries(page["extract"]):
        definitions = [
            line
            for _, heading, lines in sections
            if heading in ("Proper noun", "Name", "Noun")
            for line in lines
            if _SOURCE_DEFINITION.search(line) and not _SURNAME.match(line)
        ]
        if entry_language != language or not definitions:
            continue
        # "a female given name, equivalent to English Helen" says where to look next.
        for line in definitions:
            if _is_given_name(line) and _REFERENCE.search(line):
                result.facts.append(f"[{language}] Definition: {line}")
                _add_links(result, line)
        for _, heading, lines in sections:
            if heading == "Etymology" and lines:
                line = _DOUBTED.sub("", _PLACEHOLDER.sub("", lines[0])).strip()
                if line:
                    result.facts.append(f"[{language}] Etymology: {line}")
                    _add_links(result, line)
    return result


def extract_facts(page: dict) -> NameFacts:
    """Pull the given-name facts out of a page. `facts` is empty if it has none."""
    title = page["title"]
    result = NameFacts(title=title, url=_permanent_link(page))

    for language, sections in _entries(page["extract"]):
        if language not in LANGUAGES:
            continue
        definitions = [
            line
            for _, heading, lines in sections
            if heading in ("Proper noun", "Name", "Noun")
            for line in lines
            if _is_given_name(line)
        ]
        if not definitions:
            continue
        if any("surname" in line for line in definitions):
            # "transferred from the surname" explains nothing without the surname's origin.
            definitions += [
                line
                for _, heading, lines in sections
                if heading == "Proper noun"
                for line in lines
                if "surname" in line.lower() and not _GIVEN_NAME.search(line)
            ]

        etymology = []
        extras = []
        for _, heading, lines in sections:
            lines = [text for text in (_DOUBTED.sub("", line).strip() for line in lines) if text]
            if heading == "Etymology":
                etymology += [t for t in (_PLACEHOLDER.sub("", l).strip() for l in lines) if t]
            elif heading in _KEPT_HEADINGS:
                extras += [f"{heading}: {line}" for line in lines]

        result.facts += [f"[{language}] Definition: {line}" for line in definitions]
        result.facts += [f"[{language}] Etymology: {line}" for line in etymology]
        result.facts += [f"[{language}] {line}" for line in extras]

        for line in definitions + etymology:
            _add_links(result, line)
        for line in definitions:
            # "from Irish, anglicized form of Ciarán": the name or the one it is a form of.
            for language in _FROM_LANGUAGE.findall(line):
                for word in [*re.findall(_NAME, " ".join(_REFERENCE.findall(line))), title]:
                    source = (_SOURCE_LANGUAGES[language], word)
                    if word not in _NOT_REFERENCES and source not in result.sources:
                        result.sources.append(source)
        if etymology or any(
            _GIVEN_NAME.search(line) and _ORIGIN.search(line) for line in definitions
        ):
            result.has_origin = True

    return result


def gather_facts(name: str, client: WiktionaryClient, max_pages: int = 4) -> list[NameFacts]:
    """Facts for a name, followed by those of the names it is said to derive from.

    "Niclas" only says it is a variant of Niklas, so the origin is a link or two away.
    If none of them gives a meaning, their other links are followed until one does.
    Returns an empty list unless the name itself has a given-name entry stating an origin.
    """
    page = client.page(name)
    if page is None:
        return []
    first = extract_facts(page)
    if not first.facts or not first.has_origin:
        return []

    found = [first]
    seen = {name, first.title}
    queue = list(first.references)
    while queue and len(found) < max_pages:
        title = queue.pop(0)
        if title in seen:
            continue
        seen.add(title)
        page = client.page(title)
        if page is None:
            continue
        related = extract_facts(page)
        if related.facts:
            found.append(related)
            queue += related.references
    return found + _look_up_meaning(found, client)


def _look_up_meaning(found: list[NameFacts], client: WiktionaryClient, max_lookups: int = 10) -> list[NameFacts]:
    """The pages that lead to a meaning that the facts found so far lack, if there is one.

    Breadth first, so the nearest name with a meaning wins. Only the pages on the way to it
    are returned: the text has to explain the link, and must not pick up dead ends.
    """
    # A biblical name can carry the meaning of a Greek name it was mixed up with (Simon),
    # so its Hebrew entry is read even when there is a meaning already.
    only_hebrew = any(facts.meanings for facts in found)
    seen = {(None, facts.title) for facts in found}
    queue = [(link, []) for facts in found for link in _links(facts)]
    # Where the names come from first; those they are only related to last.
    queue.sort(key=lambda item: item[0][1] in {title for facts in found for title in facts.cognates})
    while queue and max_lookups:
        link, path = queue.pop(0)
        language, title = link
        if link in seen or (only_hebrew and language != "Hebrew"):
            continue
        seen.add(link)
        max_lookups -= 1
        page = client.page(title)
        if page is None:
            continue
        facts = extract_source_facts(page, language) if language else extract_facts(page)
        if facts.meanings:
            return [*path, facts]
        if facts.facts:
            queue += [(next_link, [*path, facts]) for next_link in _links(facts)]
    return []


def _links(facts: NameFacts) -> list[tuple[Optional[str], str]]:
    """(language, page title) of the names to try next; None is one of our own languages."""
    return [
        *reversed(facts.sources),
        *((None, title) for title in facts.references),
        *((None, title) for title in facts.cognates),
    ]

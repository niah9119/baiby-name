"""Generate the famous-bearer seed CSV from Wikidata.

One batched SPARQL query per (country, occupation): the person's own QID, their
label, their P735 given names, and their single-token aliases across all
languages. Aliases matter because short forms live there and only there --
"Leo" for Lionel Messi is a Spanish alias, absent from the English ones.

Constraints that are not optional:
  * ?person wdt:P31 wd:Q5   -- without it the results include streets and lists
  * no /wdt:P279* traversal -- it times out on the public endpoint
  * one country per query   -- five in a VALUES block also times out
"""
import argparse
import csv
import os
import re
import sys
import time
from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

SPARQL = "https://query.wikidata.org/sparql"
# Deliberately generic: set the variable to add contact details rather than committing them.
UA = os.environ.get("WIKIMEDIA_USER_AGENT", "famous-bearer-import/0.1")

# NOTE: Denmark is Q756617 (Kingdom of Denmark), NOT Q35 (Denmark).
# P27 on Danish people points at the Kingdom: 59,661 humans vs 1.
COUNTRIES = OrderedDict([("SE", "Q34"), ("NO", "Q20"), ("DK", "Q756617"), ("GB", "Q145"), ("US", "Q30")])

# Smaller countries publish fewer notable people; a uniform threshold empties them.
COUNTRY_THRESHOLD = {"SE": 20, "NO": 20, "DK": 8, "GB": 60, "US": 80}

# A bearer's nationality does not bound their relevance (#109). Messi is Argentinian and
# shapes naming in Scandinavia; Haaland is Norwegian and shapes naming in South America.
# So we also query worldwide, with a much higher notability bar so the list stays curated:
# at sitelinks > 120 there are only a handful of footballers on Earth.
GLOBAL_THRESHOLD = 120
GLOBAL_COUNTRY_LABEL = "WW"   # bearer is globally notable; nationality is not a launch country

# Only link to names that exist in the Name Universe. This is what separates a real
# short form ("Henke") from a surname ("Chaplin") or a transliteration.
def _load_universe():
    """Names already in the Name Universe, read from the canonical importer output.

    Bearer names are linked only to names that exist here; that is what separates a
    real short form ("Henke" for Henrik) from a surname or a transliteration.
    """
    from .config import CANONICAL_CSV_PATHS
    import csv as _csv
    names = set()
    for path in CANONICAL_CSV_PATHS():
        with open(path, encoding="utf-8") as fh:
            for row in _csv.DictReader(fh):
                names.add(row["name"])
    return names

# subcategory -> [(occupation qid, per-country sitelink threshold)]
OCCUPATIONS = {
    "MOVIE_STAR": [("Q10800557", 0), ("Q33999", 0)],
    "SPORTS_STAR": [("Q937857", 0), ("Q10833314", 0), ("Q11774891", 0), ("Q13381863", 0), ("Q13381376", 0)],
}

# ---------------------------------------------------------------------------
# Royalty (#180)
#
# Royals are selected by what makes them royal, not by occupation and citizenship:
# princes and consorts have no "monarch" occupation, and Henry VIII was never a UK citizen.
# ---------------------------------------------------------------------------

# Notability bars, in sitelinks (inclusive).
MONARCH_BAR = 25    # monarchs of the launch countries
FAMILY_BAR = 35     # family and consorts: keeps today's families, drops distant relatives
WORLD_BAR = GLOBAL_THRESHOLD + 1    # monarchs of anywhere else, as for other global bearers

# (kind, QID, English label, realm, bar). Every label was read back from Wikidata.
# Order matters: the first entry that reaches a person decides the realm of someone whose
# name does not say it (Cnut the Great ruled Denmark, Norway and England).
ROYAL_EVIDENCE = [
    ("position", "Q18341329", "Monarch of Denmark", "DK", MONARCH_BAR),
    ("position", "Q124086099", "King of Denmark", "DK", MONARCH_BAR),
    ("position", "Q1294765", "Monarch of Norway", "NO", MONARCH_BAR),
    ("position", "Q124088226", "King of Norway", "NO", MONARCH_BAR),
    ("position", "Q1268572", "Monarch of Sweden", "SE", MONARCH_BAR),
    ("position", "Q18810062", "Monarch of England", "GB", MONARCH_BAR),
    ("position", "Q12716207", "Monarch of Scotland", "GB", MONARCH_BAR),
    ("position", "Q110324075", "Monarch of Great Britain", "GB", MONARCH_BAR),
    ("position", "Q9134365", "Monarch of the United Kingdom", "GB", MONARCH_BAR),
    ("house", "Q81589", "House of Windsor", "GB", FAMILY_BAR),
    ("house", "Q201625", "House of Bernadotte", "SE", FAMILY_BAR),
    ("house", "Q111201485", "House of Glücksburg (Denmark)", "DK", FAMILY_BAR),
    ("house", "Q111201030", "House of Glücksburg (Norway)", "NO", FAMILY_BAR),
    ("position", "Q109671908", "Prince of the United Kingdom", "GB", FAMILY_BAR),
    ("position", "Q109119435", "Princess of the United Kingdom", "GB", FAMILY_BAR),
    ("position", "Q4971429", "British prince", "GB", FAMILY_BAR),
    ("position", "Q579431", "British princess", "GB", FAMILY_BAR),
    ("position", "Q19946212", "Consort of the United Kingdom", "GB", FAMILY_BAR),
    ("position", "Q110627307", "Princess of Sweden", "SE", FAMILY_BAR),
    ("position", "Q124086300", "Prince of Denmark", "DK", FAMILY_BAR),
    ("position", "Q115958862", "Princess of Denmark", "DK", FAMILY_BAR),
    ("position", "Q66428194", "Queen consort of Denmark", "DK", FAMILY_BAR),
    ("position", "Q97945084", "Queen Consort of Norway", "NO", FAMILY_BAR),
    ("position", "Q106977627", "Queen Consort of Sweden", "SE", FAMILY_BAR),
    ("occupation", "Q116", "monarch", None, WORLD_BAR),
    ("occupation", "Q12097", "king", None, WORLD_BAR),
]

# Wikidata records the same office as position held (P39) or noble title (P97), or both.
ROYAL_PROPERTY = {
    "position": "(wdt:P39|wdt:P97)",
    "house": "wdt:P53",
    "occupation": "wdt:P106",
}

# England, Scotland, Wales and Great Britain are all today's GB.
REALM_WORDS = [
    ("GB", ("england", "scotland", "great britain", "united kingdom", "wales", "british")),
    ("SE", ("sweden", "swedish")),
    ("NO", ("norway", "norwegian")),
    ("DK", ("denmark", "danish")),
]

# "King of Romania" -> "Romania"
SOVEREIGN_TITLE = re.compile(
    r"^(?:monarch|king|queen(?: consort)?|emperor|empress|tsar) of (?:the )?(.+)$", re.IGNORECASE)

# "Karl XII", "Erik XIV of Sweden" -> the name before the regnal number
REGNAL_NAME = re.compile(r"^(\w+) [IVX]+\b")

# "Philip II of Spain": a regnal number followed by a realm
REGNAL_REALM = re.compile(r"\b[IVX]+ of ")

# Bearers that were once filed under the wrong country, and where they belong.
ONCE_MISFILED = {
    "Q930013": "WW",   # Michael I of Romania, was GB
    "Q153940": "DK",   # Christian I of Denmark, was SE
    "Q347954": "SE",   # Magnus I of Sweden, was DK
}

# Aliases that are not a name the person is known by. "Avni" is Mehmed II's pen name.
WRONG_ALIASES = {("Q34503", "Avni")}

# Titles that are an office, not a personal name: a bearer whose "given name" is one of
# these is being listed under his job, not his name.
NOT_NAMES = {"king", "queen", "prince", "princess", "monarch", "sovereign", "consort",
             "regent", "ruler", "royalty", "emperor", "empress", "khan", "shah", "sultan"}

# Single Latin-script token, capitalised, plausible name length.
NAME_TOKEN = re.compile(r"^[A-ZÅÄÖÆØÉÈÜ][a-zåäöæøéèü'\-]{1,14}$")

QUERY = """
SELECT ?person ?personLabel ?sitelinks
       (GROUP_CONCAT(DISTINCT STR(?gnLabel); separator="|") AS ?givenNames)
       (GROUP_CONCAT(DISTINCT STR(?alias);  separator="|") AS ?aliases) WHERE {{
  ?person wdt:P31 wd:Q5;
          wdt:P106 wd:{occ};
          wdt:P27 wd:{country};
          wdt:P735 ?gn;
          wikibase:sitelinks ?sitelinks.
  FILTER(?sitelinks > {threshold})
  ?gn rdfs:label ?gnLabel. FILTER(lang(?gnLabel) = "en")
  ?person rdfs:label ?personLabel. FILTER(lang(?personLabel) = "en")
  OPTIONAL {{ ?person skos:altLabel ?alias. }}
}}
GROUP BY ?person ?personLabel ?sitelinks
ORDER BY DESC(?sitelinks)
LIMIT 200
"""


GLOBAL_QUERY = """
SELECT ?person ?personLabel ?sitelinks
       (GROUP_CONCAT(DISTINCT STR(?gnLabel); separator="|") AS ?givenNames)
       (GROUP_CONCAT(DISTINCT STR(?alias);  separator="|") AS ?aliases) WHERE {{
  ?person wdt:P31 wd:Q5;
          wdt:P106 wd:{occ};
          wdt:P735 ?gn;
          wikibase:sitelinks ?sitelinks.
  FILTER(?sitelinks > {threshold})
  ?gn rdfs:label ?gnLabel. FILTER(lang(?gnLabel) = "en")
  ?person rdfs:label ?personLabel. FILTER(lang(?personLabel) = "en")
  OPTIONAL {{ ?person skos:altLabel ?alias. }}
}}
GROUP BY ?person ?personLabel ?sitelinks
ORDER BY DESC(?sitelinks)
LIMIT 200
"""


ROYAL_QUERY = """
SELECT ?person ?personLabel ?sitelinks
       (GROUP_CONCAT(DISTINCT STR(?gnLabel); separator="|") AS ?givenNames)
       (GROUP_CONCAT(DISTINCT STR(?alias);  separator="|") AS ?aliases)
       (GROUP_CONCAT(DISTINCT STR(?title);  separator="|") AS ?titles) WHERE {{
  ?person {prop} wd:{qid};
          wdt:P31 wd:Q5;
          wikibase:sitelinks ?sitelinks.
  FILTER(?sitelinks >= {bar})
  ?person rdfs:label ?personLabel. FILTER(lang(?personLabel) = "en")
  OPTIONAL {{ ?person wdt:P735 ?gn. ?gn rdfs:label ?gnLabel. FILTER(lang(?gnLabel) = "en") }}
  OPTIONAL {{ ?person skos:altLabel ?alias. }}
  OPTIONAL {{ ?person wdt:P39|wdt:P97 ?t. ?t rdfs:label ?title. FILTER(lang(?title) = "en") }}
}}
GROUP BY ?person ?personLabel ?sitelinks
ORDER BY DESC(?sitelinks) ?person
"""


def royal_query(kind, qid_, bar):
    return ROYAL_QUERY.format(prop=ROYAL_PROPERTY[kind], qid=qid_, bar=bar)


def run_royal(evidence, attempts=4):
    """Rows for one ROYAL_EVIDENCE entry. Raises when it fails or is empty: a partial
    royal list would silently drop people from the CSV."""
    kind, qid_, label, _realm, bar = evidence
    problem = None
    for attempt in range(attempts):
        if attempt:
            time.sleep(5 * attempt)
        try:
            r = requests.get(SPARQL, params={"query": royal_query(kind, qid_, bar)}, timeout=90,
                             headers={"Accept": "text/csv", "User-Agent": UA})
        except requests.RequestException as e:
            problem = type(e).__name__
            continue
        if r.status_code == 200 and r.text.startswith("person"):
            rows = list(csv.DictReader(r.text.splitlines()))
            if rows:
                return rows
            problem = "no rows"
        else:
            problem = f"HTTP {r.status_code}"
    raise RuntimeError(f"royal query {kind} {qid_} ({label}) failed: {problem}")


def realm_of(text):
    """The launch country a name or title mentions, or None."""
    low = (text or "").lower()
    for cc, words in REALM_WORDS:
        if any(w in low for w in words):
            return cc
    return None


def royal_country(public_name, titles, cc):
    """The country a royal is tagged with.

    The person's own name decides when it names a realm: a launch country ("Christian I
    of Denmark"), or a foreign one they reigned over ("Michael I of Romania", worldwide).
    Otherwise it is the realm of the evidence that reached them, then the realm of a
    title they hold, then worldwide.
    """
    named = realm_of(public_name)
    if named:
        return named
    reigned = [m.group(1) for m in map(SOVEREIGN_TITLE.match, titles) if m]
    if REGNAL_REALM.search(public_name) or any(
            re.search(rf"\bof {re.escape(realm)}\b", public_name) for realm in reigned):
        return GLOBAL_COUNTRY_LABEL
    if cc:
        return cc
    return next(filter(None, map(realm_of, reigned)), GLOBAL_COUNTRY_LABEL)


def run_global(occ, threshold):
    """Notable people worldwide, regardless of nationality (#109)."""
    q = GLOBAL_QUERY.format(occ=occ, threshold=threshold)
    r = requests.get(SPARQL, params={"query": q}, timeout=180,
                     headers={"Accept": "text/csv", "User-Agent": UA})
    if r.status_code != 200 or not r.text.startswith("person"):
        return None
    return list(csv.DictReader(r.text.splitlines()))


def run(occ, country, threshold):
    q = QUERY.format(occ=occ, country=country, threshold=threshold)
    r = requests.get(SPARQL, params={"query": q}, timeout=180,
                     headers={"Accept": "text/csv", "User-Agent": UA})
    if r.status_code != 200 or not r.text.startswith("person"):
        return None
    return list(csv.DictReader(r.text.splitlines()))


def select_known_names(public_name, given, aliases, universe):
    """Names the person is publicly *known* by (#108).

    P735 is multi-valued and returns every given name, including middle names nobody
    associates with the person -- Luke Shaw is "Luke Paul Hoare Shaw", so P735 yields
    Paul and he ends up listed under /names/Paul. So a P735 name is kept only when it
    appears in the public name.

    Aliases are different: an alias *is* a name the person is known by, which is what
    preserves "Leo" for Lionel Messi -- absent from "Lionel Messi", present in the
    Spanish aliases. Aliases equal to the surname are dropped, though: being called
    "Chaplin" is not being named Chaplin.
    """
    pub = public_name.lower()
    surname = pub.split()[-1] if pub.split() else ""

    kept = [g for g in given if g.lower() in pub]
    kept += [a for a in aliases if a.lower() != surname and a.lower() not in {k.lower() for k in kept}]

    return [n for n in OrderedDict.fromkeys(kept)
            if n in universe and n.lower() not in NOT_NAMES]


def collect(rows, sub, cc, universe, seen):
    """Fold query rows into `seen`, keyed by the person's own QID."""
    added = 0
    for row in rows:
        pid = qid(row.get("person"))
        if not pid or pid in seen:
            continue
        names = select_known_names(
            row["personLabel"],
            [g for g in (row.get("givenNames") or "").split("|") if g],
            [a for a in (row.get("aliases") or "").split("|") if NAME_TOKEN.match(a)],
            universe,
        )
        if not names or len(names) > 6:
            continue
        seen[pid] = {
            "public_name": row["personLabel"],
            "subcategory": sub,
            "given_names": ";".join(names),
            "country": cc,
            "wikidata_id": pid,
            "sitelinks": row["sitelinks"],
        }
        added += 1
    return added


def qid(url):
    m = re.search(r"/(Q\d+)$", url or "")
    return m.group(1) if m else None


def royal_names(pid, public_name, given, aliases, universe):
    """`select_known_names`, plus regnal names: Wikidata labels Karl XII "Carl XII of
    Sweden" and gives him the name "Karl", which only the alias "Karl XII" confirms."""
    regnal = {m.group(1) for m in map(REGNAL_NAME.match, aliases) if m}
    own = REGNAL_NAME.match(public_name)
    extra = ([own.group(1)] if own else []) + [g for g in given if g in regnal]
    # Sorted, because the endpoint returns aliases in no fixed order.
    single = sorted(a for a in aliases if NAME_TOKEN.match(a) and (pid, a) not in WRONG_ALIASES)
    return select_known_names(public_name, given, extra + single, universe)


def collect_royal(rows, universe, seen, cc=None, bar=FAMILY_BAR, evidence=""):
    """Fold royal query rows into `seen`, keyed by the person's own QID (#180)."""
    added = 0
    for row in rows:
        pid = qid(row.get("person"))
        if not pid or pid in seen or int(row["sitelinks"]) < bar:
            continue
        names = royal_names(
            pid,
            row["personLabel"],
            sorted(g for g in (row.get("givenNames") or "").split("|") if g),
            (row.get("aliases") or "").split("|"),
            universe,
        )
        if not names or len(names) > 6:
            continue
        titles = [t for t in (row.get("titles") or "").split("|") if t]
        country = royal_country(row["personLabel"], titles, cc)
        if country == GLOBAL_COUNTRY_LABEL and int(row["sitelinks"]) < WORLD_BAR:
            continue    # e.g. a British prince who became King of Hanover
        seen[pid] = {
            "public_name": row["personLabel"],
            "subcategory": "ROYALTY",
            "given_names": ";".join(names),
            "country": country,
            "wikidata_id": pid,
            "sitelinks": row["sitelinks"],
            "evidence": evidence,
        }
        added += 1
    return added


def collect_all_royals(universe, seen):
    # Three at a time: the public endpoint limits concurrent queries per client.
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(run_royal, ROYAL_EVIDENCE))
    for (kind, qid_, label, cc, bar), rows in zip(ROYAL_EVIDENCE, results):
        added = collect_royal(rows, universe, seen, cc, bar, f"{kind}: {label}")
        print(f"  ROYALTY      {cc or GLOBAL_COUNTRY_LABEL} {label:30s} -> {added:3d} new "
              f"(of {len(rows)})", file=sys.stderr)


def check_realm_tags(rows):
    """Stop the run when a royal's country contradicts the realm in their name, or when a
    once-misfiled bearer is back under the wrong country (#180)."""
    problems = []
    for r in rows:
        expected = ONCE_MISFILED.get(r["wikidata_id"]) or realm_of(r["public_name"])
        if expected and expected != r["country"]:
            problems.append(f"{r['public_name']}: tagged {r['country']}, expected {expected}")
    if problems:
        raise SystemExit("realm tag mismatch:\n  " + "\n  ".join(problems))


def royalty_diff(old_rows, new_rows):
    """What changed in the ROYALTY rows, as text for the hand review (#180)."""
    old, new = ({r["wikidata_id"]: r for r in rows if r["subcategory"] == "ROYALTY"}
                for rows in (old_rows, new_rows))

    def counts(rows):
        return ", ".join(f"{cc}={n}" for cc, n in sorted(Counter(
            r["country"] for r in rows.values()).items()))

    def line(r, note=""):
        return f"  {r['country']} {r['public_name']} [{r['given_names']}] {r['wikidata_id']} {note}".rstrip()

    def by_country(rows):
        return sorted(rows, key=lambda r: (r["country"], r["public_name"]))

    added = [line(r, f"({r['sitelinks']} sitelinks, {r['evidence']})")
             for r in by_country(new[q] for q in new.keys() - old.keys())]
    removed = [line(r) for r in by_country(old[q] for q in old.keys() - new.keys())]
    changed = [line(new[r["wikidata_id"]], f"(was {r['country']} [{r['given_names']}])")
               for r in by_country(old[q] for q in old.keys() & new.keys())
               if r["country"] != new[r["wikidata_id"]]["country"]
               or set(r["given_names"].split(";")) != set(new[r["wikidata_id"]]["given_names"].split(";"))]

    lines = [f"before: {len(old)} ({counts(old)})", f"after:  {len(new)} ({counts(new)})"]
    for title, entries in (("ADDED", added), ("REMOVED", removed), ("CHANGED", changed)):
        lines += ["", f"== {title} ({len(entries)}) =="] + entries
    return "\n".join(lines) + "\n"


def collect_other_categories(universe, seen):
    """Movie and sports stars: worldwide first (#109), then per launch country at a lower
    bar, so nationally-notable people survive."""
    for sub, occs in OCCUPATIONS.items():
        for occ, _ in occs:
            rows = run_global(occ, GLOBAL_THRESHOLD)
            if rows is None:
                print(f"  {sub:12s} WW {occ:12s} -> query failed/timeout", file=sys.stderr)
                time.sleep(2)
                continue
            n = collect(rows, sub, GLOBAL_COUNTRY_LABEL, universe, seen)
            print(f"  {sub:12s} WW {occ:12s} -> {n:3d} new (of {len(rows)})", file=sys.stderr)
            time.sleep(1)

    for sub, occs in OCCUPATIONS.items():
        for cc, cq in COUNTRIES.items():
            for occ, thr in occs:
                rows = run(occ, cq, COUNTRY_THRESHOLD[cc])
                if rows is None:
                    print(f"  {sub:12s} {cc} {occ:12s} -> query failed/timeout", file=sys.stderr)
                    time.sleep(2)
                    continue
                added = collect(rows, sub, cc, universe, seen)
                print(f"  {sub:12s} {cc} {occ:12s} -> {added:3d} new (of {len(rows)})", file=sys.stderr)
                time.sleep(1)


def main(out_path, royalty_only=False):
    out_path = Path(out_path)
    old_rows = []
    if out_path.exists():
        with open(out_path, encoding="utf-8", newline="") as fh:
            old_rows = list(csv.DictReader(fh))
    universe = _load_universe()

    # Royals first: a royal who also acts is listed as a royal.
    royals = {}
    collect_all_royals(universe, royals)
    if royalty_only:
        kept = [r for r in old_rows if r["subcategory"] != "ROYALTY"]
        for r in kept:
            royals.pop(r["wikidata_id"], None)
    else:
        seen = dict(royals)
        collect_other_categories(universe, seen)
        kept = sorted((r for r in seen.values() if r["subcategory"] != "ROYALTY"),
                      key=lambda r: (r["subcategory"], r["country"], -int(r["sitelinks"])))
    royal_rows = sorted(royals.values(), key=lambda r: (r["country"], -int(r["sitelinks"])))
    check_realm_tags(royal_rows)

    # The file is ordered by subcategory: MOVIE_STAR, ROYALTY, SPORTS_STAR.
    rows = sorted(kept + royal_rows, key=lambda r: r["subcategory"])
    diff_path = out_path.with_suffix(".royalty-diff.txt")
    diff_path.write_text(royalty_diff(old_rows, rows), encoding="utf-8")
    with open(out_path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, extrasaction="ignore",
                           fieldnames=["public_name", "subcategory", "given_names", "country", "wikidata_id"])
        w.writeheader()
        w.writerows(rows)
    print(f"\n  wrote {len(rows)} bearers to {out_path}\n  royalty changes to review: {diff_path}",
          file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate the famous-bearer CSV from Wikidata.")
    parser.add_argument("out_path")
    parser.add_argument("--royalty-only", action="store_true",
                        help="regenerate only the ROYALTY rows; keep the file's other rows as they are")
    args = parser.parse_args()
    main(args.out_path, args.royalty_only)

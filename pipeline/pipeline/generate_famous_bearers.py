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
import csv
import os
import re
import sys
import time
from collections import OrderedDict

import requests

SPARQL = "https://query.wikidata.org/sparql"
# Deliberately generic: set the variable to add contact details rather than committing them.
UA = os.environ.get("WIKIMEDIA_USER_AGENT", "famous-bearer-import/0.1")

# NOTE: Denmark is Q756617 (Kingdom of Denmark), NOT Q35 (Denmark).
# P27 on Danish people points at the Kingdom: 59,661 humans vs 1.
COUNTRIES = OrderedDict([("SE", "Q34"), ("NO", "Q20"), ("DK", "Q756617"), ("GB", "Q145"), ("US", "Q30")])

# QID -> launch country, for the country a royal query was run for.
COUNTRIES_BY_QID = {cq: cc for cc, cq in COUNTRIES.items()}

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
    from .config import CANONICAL_CSV_PATH
    import csv as _csv
    names = set()
    with open(CANONICAL_CSV_PATH, encoding="utf-8") as fh:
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
# A royal is selected by what makes them royal, never by occupation alone: princes,
# princesses and consorts have no "monarch" occupation, which is why William, Anne,
# Victoria of Sweden and Crown Prince Haakon were all missing from the old list.
# Four kinds of evidence count, each with its own notability bar. Every QID below was
# read back from the Wikidata SPARQL endpoint and its English label checked.
# ---------------------------------------------------------------------------

# Occupation (P106) that is a royal office in itself.
ROYAL_OCCUPATIONS = [
    ("Q116", "monarch"),
    ("Q12097", "king"),
    ("Q116538", "crown prince"),
    ("Q2304859", "sovereign"),
    ("Q2762318", "heir apparent"),
    ("Q5784340", "consort"),
    ("Q477406", "regent"),
    ("Q1097498", "ruler"),
    ("Q11573099", "royalty"),
    ("Q16511993", "queen"),
]

# Noble title (P97). P97 points at a title item; the class of those items is "noble
# title" (Q355567), so a title item qualifies through that class.
NOBLE_TITLE_CLASS = "Q355567"

# Royal house (P53). Membership in one of these is royal status in itself. Every QID
# was read back from the endpoint with `wd:<qid> rdfs:label ?l FILTER(lang(?l)="en")`
# and the English label checked before it was written here.
ROYAL_HOUSES = [
    ("Q201625", "House of Bernadotte", "SE"),
    ("Q155594", "House of Oldenburg", "NO"),        # Sweden, Norway and Denmark share it
    ("Q1518738", "House of Estridsen", "DK"),
    ("Q111201485", "House of Glücksburg (Denmark)", "DK"),
    # House of Windsor has NO verified QID (the issue guessed Q9478, which is a shopping
    # centre in Lyon). Elizabeth II carries P53 House of Windsor, so the house is matched
    # by its English label below instead of by a QID.
    ("LABEL:House of Windsor", "House of Windsor", "GB"),
]

# A title whose English label is exactly this names a realm in its own words. This is how
# "William, Prince of Wales", "Princess Charlotte of Cambridge" and "Crown Princess
# Victoria of Sweden" are picked up without a per-title QID: the label is part of the
# title's identity, and the realm check below then fixes the country tag.
ROYAL_TITLE_LABELS = {
    "Prince of Wales", "Princess Royal", "Duke of Edinburgh", "Duke of Sussex",
    "Duke of Cambridge", "Duke of York", "Earl of Wessex", "Earl of Forfar",
    "Prince of Sweden", "Prince of Norway", "Prince of Denmark",
}

# Notability bars, in sitelinks. Membership of a named royal house or a royal office
# needs little: the house or the office is the curation. Anyone else (a princess by
# marriage, a cousin, a monarch of a realm nobody tags) has to be notable on their own.
ROYAL_BAR = {
    "house": 25,       # a member of a named royal house
    "office": 25,      # monarch, king, queen, heir apparent, consort, regent, ruler ...
    "title": 60,       # bears a prince/princess title, no royal house and no office
    "global": 120,     # royal evidence but no house and no realm: famous worldwide
}

# Words in a title that name a realm. England, Scotland, Great Britain and Wales are all
# today's GB: a monarch of England never held UK citizenship, which is why Henry VIII and
# William the Conqueror were missing from the old list.
REALM_WORDS = [
    ("GB", ("england", "scotland", "great britain", "united kingdom", "wales", "british")),
    ("SE", ("sweden", "swedish")),
    ("NO", ("norway", "norwegian")),
    ("DK", ("denmark", "danish")),
]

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


# One query per royal evidence kind, run at the notability bar for that kind.
ROYAL_QUERY_TEMPLATE = """
SELECT ?person ?personLabel ?sitelinks ?evidence ?title ?matched
       (GROUP_CONCAT(DISTINCT STR(?gnLabel); separator="|") AS ?givenNames)
       (GROUP_CONCAT(DISTINCT STR(?alias);  separator="|") AS ?aliases) WHERE {{
  ?person wdt:P31 wd:Q5;
          wdt:P735 ?gn;
          wikibase:sitelinks ?sitelinks.
  FILTER(?sitelinks > {threshold})
  {clause}
  ?gn rdfs:label ?gnLabel. FILTER(lang(?gnLabel) = "en")
  ?person rdfs:label ?personLabel. FILTER(lang(?personLabel) = "en")
{proof}  OPTIONAL {{ ?person skos:altLabel ?alias. }}
}}
GROUP BY ?person ?personLabel ?sitelinks ?evidence ?title ?matched
ORDER BY DESC(?sitelinks)
LIMIT 1000
"""

# evidence -> the BGP that makes a person royal. {qid} is the QID from our list; a house
# with no verified QID is matched on its English label instead (see ROYAL_HOUSES).
ROYAL_EVIDENCE = {
    "occupation": '?person wdt:P106 wd:{qid}. BIND("office" AS ?evidence)',
    "house": '?person wdt:P53 {target}. BIND("house" AS ?evidence)',
    "title": '?person wdt:P97 ?title. ?title wdt:P31 wd:{qid}. BIND("title" AS ?evidence)',
}
# A royal house or a royal title we only know by its English label. The label of an item
# is its identity on Wikidata, so this is as exact as a QID and does not guess one.
LABEL_EVIDENCE = {
    "house": '?person wdt:P53 ?house. ?house rdfs:label "{label}". FILTER(lang(?house) = "en")'
             ' BIND("house" AS ?evidence)',
    "title": '?person wdt:P97 ?title. ?title rdfs:label "{label}". FILTER(lang(?title) = "en")'
             ' BIND("title" AS ?evidence)',
}


def royal_target(qid, label):
    """The SPARQL term for a royal house or title: a QID, or a verified English label."""
    return f'"{label}"@en' if qid.startswith("LABEL:") else f"wd:{qid}"


def royal_evidence_clause(kind, qid, label):
    """The triple pattern that says "this person is royal because of this"."""
    template = LABEL_EVIDENCE[kind] if qid.startswith("LABEL:") else ROYAL_EVIDENCE[kind]
    return "  " + template.format(qid=qid, target=royal_target(qid, label), label=label)


def royal_query(kind, qid, label, threshold=0):
    """The SPARQL for one kind of royal evidence. Returns the query text."""
    # ?matched carries the label of the occupation that matched: it proves the person
    # holds an office on our list, and it is what the realm check reads for an office.
    proof = ""
    if kind == "occupation":
        proof = f"  ?person wdt:P106 wd:{qid}. ?person wdt:P106 ?matched.\n"
    return ROYAL_QUERY_TEMPLATE.format(
        clause=royal_evidence_clause(kind, qid, label), proof=proof, threshold=threshold)


def run_royal(kind, qid, label, threshold=0):
    """Royals by one kind of royal evidence (#180). None means the query failed."""
    r = requests.get(SPARQL, params={"query": royal_query(kind, qid, label, threshold)},
                     timeout=180, headers={"Accept": "text/csv", "User-Agent": UA})
    if r.status_code != 200 or not r.text.startswith("person"):
        return None
    return list(csv.DictReader(r.text.splitlines()))


def realm_of(text):
    """The country a title or office names, or None when it names none.

    England, Scotland, Great Britain and Wales are all today's GB (#180): monarchs of
    England held no UK citizenship, so their realm has to come from the title.
    """
    low = (text or "").lower()
    for cc, words in REALM_WORDS:
        if any(w in low for w in words):
            return cc
    return None


def royal_bar(evidence, realms):
    """The sitelinks bar for one bearer.

    Membership of a named royal house, or holding a royal office, is the curation: the
    house or the office is what makes the list curated. A bearer whose only royal
    evidence is a prince/princess title, with no house and no realm of their own, has to
    be famous worldwide instead.
    """
    if realms and evidence in ("house", "office"):
        return ROYAL_BAR[evidence]
    return ROYAL_BAR["global"]


def royal_queries():
    """Every (evidence kind, QID or label, sitelinks bar) the ROYALTY pass runs."""
    for qid, label, _cc in ROYAL_HOUSES:
        yield "house", qid, label, ROYAL_BAR["house"]
    for qid, label in ROYAL_OCCUPATIONS:
        yield "occupation", qid, label, ROYAL_BAR["office"]
    # A prince or princess by title, with no house and no realm named: the label has to
    # be exactly one of ours, so no minor nobility slips in.
    for label in sorted(ROYAL_TITLE_LABELS):
        yield "title", "LABEL:" + label, label, ROYAL_BAR["title"]
    # Any noble title at all, for the royals whose title we do not list by name.
    yield "title", NOBLE_TITLE_CLASS, "noble title", ROYAL_BAR["title"]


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

    return [n for n in OrderedDict.fromkeys(kept) if n in universe]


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


def collect_royal(rows, universe, seen):
    """Fold royal query rows into `seen` (#180).

    The country tag comes from the realm the bearer's title or office names when it
    names one, and from their citizenship otherwise. That single rule removes the wrong
    links the old list had: Michael I of Romania was tagged GB, Christian I of Denmark
    was tagged SE, and Magnus I of Sweden was tagged DK.
    """
    added = 0
    for row in rows:
        pid = qid(row.get("person"))
        evidence = (row.get("evidence") or "").strip()
        if not pid or evidence not in ROYAL_EVIDENCE:
            continue
        titles = [t for t in (row.get("title") or "").split("|") if t]
        matched = (row.get("matched") or "").strip()
        realms = {realm_of(t) for t in titles + [matched]}
        realms.discard(None)
        try:
            sitelinks = int(row["sitelinks"])
        except (KeyError, TypeError, ValueError):
            continue
        if sitelinks <= royal_bar(evidence, realms):
            continue
        # A title that names a realm fixes the tag; otherwise the bearer's own country,
        # or worldwide when no supported realm is involved at all.
        citizenship = qid(row.get("realm"))
        if realms:
            country = sorted(realms)[0] if len(realms) == 1 else GLOBAL_COUNTRY_LABEL
        else:
            country = COUNTRIES_BY_QID.get(citizenship) or GLOBAL_COUNTRY_LABEL
        names = select_known_names(
            row["personLabel"],
            [g for g in (row.get("givenNames") or "").split("|") if g],
            [a for a in (row.get("aliases") or "").split("|") if NAME_TOKEN.match(a)],
            universe,
        )
        if not names or len(names) > 6:
            continue
        if pid in seen:
            continue
        seen[pid] = {
            "public_name": row["personLabel"],
            "subcategory": "ROYALTY",
            "given_names": ";".join(names),
            "country": country,
            # the realm the title names, when it names one; None when it does not.
            # Only royals are checked against it (#180).
            "realm": sorted(realms)[0] if len(realms) == 1 else None,
            "wikidata_id": pid,
            "sitelinks": str(sitelinks),
        }
        added += 1
    return added


# Bearer names whose title names a realm other than the country they are tagged with.
# Michael I of Romania tagged GB, Christian I of Denmark tagged SE, Magnus I of Sweden
# tagged DK: all three came from a query keyed on citizenship instead of on the title.
MISFILED_BEARERS = {
    "Michael I of Romania", "Christian I of Denmark", "Magnus I of Sweden",
}


def check_realm_tags(rows):
    """Regression check (#180): a bearer's country tag must match the realm in their
    title whenever that title names a realm.

    The check needs the titles, which are not part of the CSV, so it reads them from the
    rows the queries returned: `collect_royal` records the realm of every royal it keeps
    in `seen[pid]["realm"]`. Failures are printed and the run stops, because a wrong tag
    is exactly the bug this issue was filed for.
    """
    problems = []
    for r in rows:
        realm = r.get("realm")
        if realm and realm != r["country"]:
            problems.append(f"{r['public_name']}: title says {realm}, tagged {r['country']}")
        elif r["public_name"] in MISFILED_BEARERS:
            problems.append(f"{r['public_name']}: this title names another realm")
    if problems:
        raise SystemExit("realm tag mismatch:\n  " + "\n  ".join(problems))


def main(out_path):
    universe = _load_universe()
    seen = {}

    # Pass 1: globally notable people, any nationality (#109).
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

    # Pass 2: royalty, by what makes a person royal (#180) -- royal house, royal office,
    # royal title. One query per evidence, at that evidence's own notability bar.
    for kind, qid_, label, thr in royal_queries():
        rows = run_royal(kind, qid_, label, thr)
        if rows is None:
            print(f"  ROYALTY      {kind:10s} {label:28s} -> query failed/timeout", file=sys.stderr)
            time.sleep(2)
            continue
        added = collect_royal(rows, universe, seen)
        print(f"  ROYALTY      {kind:10s} {label:28s} -> {added:3d} new (of {len(rows)})", file=sys.stderr)
        time.sleep(1)

    # Pass 3: per launch country, at a lower bar, so nationally-notable people survive.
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

    rows = sorted(seen.values(), key=lambda r: (r["subcategory"], r["country"], -int(r["sitelinks"])))
    check_realm_tags([r for r in rows if r["subcategory"] == "ROYALTY"])
    with open(out_path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["public_name", "subcategory", "given_names", "country", "wikidata_id"])
        w.writeheader()
        for r in rows:
            w.writerow({k: r[k] for k in w.fieldnames})
    print(f"\n  wrote {len(rows)} bearers to {out_path}", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1])

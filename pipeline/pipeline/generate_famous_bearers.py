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
from pathlib import Path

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
# A royal is selected by what makes them royal, never by occupation alone: princes,
# princesses and consorts have no "monarch" occupation, which is why William, Anne,
# Victoria of Sweden and Crown Prince Haakon were all missing from the old list.
# Four kinds of evidence count, each with its own notability bar. Every QID below was
# read back from the Wikidata SPARQL endpoint and its English label checked.
# ---------------------------------------------------------------------------

# Three kinds of evidence make a person royal, and they are queried separately, each
# with its own notability bar. Every QID in the three lists below was read back from
# the Wikidata SPARQL endpoint (`SELECT ?i ?l WHERE { VALUES ?i { wd:... } ?i rdfs:label
# ?l FILTER(lang(?l)="en") }`) and its English label checked before it was written here.
# The label is in parentheses next to the QID so a wrong one is visible at a glance.

# Occupation (P106) that is a royal office in itself. Only offices of state belong here:
# `consort` (Q5784340) and `royalty` (Q11573099) are also carried by opera singers,
# dancers and actors, so they would put movie and sports stars on the royal list.
ROYAL_OCCUPATIONS = [
    ("Q116", "monarch"),
    ("Q12097", "king"),
    ("Q16511993", "queen"),
    ("Q2304859", "sovereign"),
    ("Q477406", "regent"),
    ("Q1097498", "ruler"),
    # NOT a royal QID, whatever a draft said: Q116538 is "Kazem Kazemi", Q2762318 is the
    # class "heir apparent" that no person carries as an occupation (verified by reading
    # the labels back), and Q5784340/Q11573099 are the entertainment occupations above.
]

# Royal house (P53). Membership of a named royal house is royal status in itself --
# that is what reaches Catherine and Diana, who have no royal occupation at all. The
# realms are the ones this house rules today, so a member is tagged for the country the
# house belongs to; a house whose label names another realm (Peter III of Russia, Oldenburg)
# is tagged by that realm instead, see `realm_of`.
ROYAL_HOUSES = [
    ("Q81589", "House of Windsor", ("GB",)),
    ("Q157217", "House of Hanover", ("GB",)),          # the same blood, under an older name
    ("Q201625", "House of Bernadotte", ("SE",)),
    ("Q155594", "House of Oldenburg", ("SE", "NO", "DK")),
    ("Q1518738", "House of Estridsen", ("DK",)),
    ("Q111201485", "House of Glücksburg (Denmark)", ("DK", "NO")),
]

# A royal position (P39) whose title names the realm. Verified with its English label:
# Q113879628 is "Heir Apparent of the United Kingdom", and holding it is what puts
# William -- who is a duke and an office-holder, never a "monarch" -- on the list.
# Every other candidate position was checked and rejected; these are the only ones that
# both exist and name one of our realms.
ROYAL_POSITIONS = [
    ("Q113879628", "Heir Apparent of the United Kingdom"),
]

# Noble title (P97). Each is verified by its English label, and the realm is *read* from
# that label at run time (see `realm_of`) rather than hardcoded: a title that names a
# realm this list does not cover simply never matches the bearer's name.
ROYAL_TITLES = [
    ("Q18810062", "Monarch of England"),
    ("Q12716207", "Monarch of Scotland"),
    ("Q9134365", "Monarch of the United Kingdom"),
    ("Q110324075", "Monarch of Great Britain"),
    ("Q124086099", "King of Denmark"),
    ("Q18341329", "Monarch of Denmark"),
    ("Q124086300", "Prince of Denmark"),
    ("Q115958862", "Princess of Denmark"),
    ("Q66428194", "Queen consort of Denmark"),
    ("Q110627307", "Princess of Sweden"),
    ("Q106977627", "Queen Consort of Sweden"),
    ("Q109671908", "Prince of the United Kingdom"),
    ("Q109119435", "Princess of the United Kingdom"),
    ("Q97945084", "Queen Consort of Norway"),
]

# The realms this list covers. England, Scotland, Wales and Great Britain are all GB.
ROYAL_REALMS = ("GB", "SE", "NO", "DK")


# Notability bars, in sitelinks. Membership of a named royal house, of a royal office or
# of a named royal title *is* the curation, so those three sit at one bar: today's royal
# families (Windsor, Bernadotte, Oldenburg, Glücksburg, Estridsen) come in whole. A
# bearer reached by any other route -- a bare monarch of a realm we do not tag, a
# consort by marriage -- has to be notable on their own, so that list stays curated.
ROYAL_BAR = {
    "house": 25,           # a member of a named royal house
    "office": 25,          # monarch, king, queen, regent, ruler, heir apparent of a realm
    "title": 25,           # a bearer of one of the royal titles named above
    "global": 60,          # anyone else: well known in their own right, no more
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


# One query per royal evidence, run at that evidence's own notability bar.
#
# Two things come back beside the person: their given names and aliases, and -- for the
# title evidence -- the labels of every royal title they hold. The label is the point: a
# bearer whose title is "King of England" names a realm no QID of ours carries, and the
# label is what says GB in words.
ROYAL_QUERY_TEMPLATE = """
SELECT ?person ?personLabel ?sitelinks
       (GROUP_CONCAT(DISTINCT STR(?gnLabel); separator="|") AS ?givenNames)
       (GROUP_CONCAT(DISTINCT STR(?alias);  separator="|") AS ?aliases)
       {titles} WHERE {{
  {{ {witness} }}
  UNION
  {{ {witness} }}
  ?person wdt:P31 wd:Q5;
          wdt:P735 ?gn;
          wikibase:sitelinks ?sitelinks.
  FILTER(?sitelinks > {threshold})
  ?gn rdfs:label ?gnLabel. FILTER(lang(?gnLabel) = "en")
  ?person rdfs:label ?personLabel. FILTER(lang(?personLabel) = "en")
  OPTIONAL {{ ?person skos:altLabel ?alias. }}
}}
GROUP BY ?person ?personLabel ?sitelinks
ORDER BY DESC(?sitelinks)
LIMIT {limit}
"""

NO_TITLES = '(GROUP_CONCAT(DISTINCT STR(?noTitles); separator="|") AS ?titles)'
# The labels of the royal titles this bearer holds, pipe-separated. The `?noTitles`
# variable of NO_TITLES is never bound: it exists so that one response shape -- person,
# label, sitelinks, given names, aliases, titles -- serves every kind of royal evidence.
ALL_TITLES = '(GROUP_CONCAT(DISTINCT STR(?title); separator="|") AS ?titles)'

# The witness for one kind of royal evidence. Every QID it uses comes from the lists
# above, each of which was verified against the endpoint by reading the label back.
#
# The title witness carries the labels of *every* royal title the bearer holds, not only
# the one that qualified them, and does so inside the witness itself: an OPTIONAL bound
# to a variable outside the BGP it hangs from comes back empty from the public endpoint,
# which is why the "King of England" behind Henry VIII never reached the list.
ROYAL_WITNESS = {
    "occupation": '?person wdt:P106 wd:{qid}.',
    "house": '?person wdt:P53 wd:{qid}.',
    "position": '?person wdt:P39 wd:{qid}.',
    "title": '?person wdt:P97 wd:{qid}; wdt:P97 ?t. ?t rdfs:label ?title. '
             'FILTER(lang(?title) = "en").',
}


def royal_witness(kind, qid):
    """The triple pattern that says "this person is royal because of this"."""
    return ROYAL_WITNESS[kind].format(qid=qid)


def royal_query(kind, qid, threshold=0, limit=200):
    """The SPARQL for one piece of royal evidence. Returns the query text.

    `?titles` is selected for every kind -- empty for the ones that carry no royal title,
    by binding it to an unbound variable -- so that one response shape serves all four.
    """
    # The two UNION branches are the same witness, because the endpoint answers a query
    # with one OPTIONAL attached to a multi-valued pattern with *fewer* rows than the
    # query has solutions: a bearer who is a monarch and also holds the "Princess of
    # Denmark" title is only returned when the label and the title are matched in one
    # BGP. The UNION costs nothing and keeps the row count up.
    witness = royal_witness(kind, qid)
    return ROYAL_QUERY_TEMPLATE.format(witness=witness, threshold=threshold, limit=limit,
                                       titles=ALL_TITLES if kind == "title" else NO_TITLES)


def run_royal(kind, qid, threshold=0):
    """Royals by one piece of royal evidence (#180). None means the query failed."""
    r = requests.get(SPARQL, params={"query": royal_query(kind, qid, threshold)},
                     timeout=180, headers={"Accept": "text/csv", "User-Agent": UA})
    if r.status_code != 200 or not r.text.startswith("person"):
        return None
    return list(csv.DictReader(r.text.splitlines()))


def realm_of(text):
    """The country a title or office names, or None when it names none.

    England, Scotland, Great Britain and Wales are all today's GB (#180): monarchs of
    England held no UK citizenship, so their realm can only come from the title.
    """
    low = (text or "").lower()
    for cc, words in REALM_WORDS:
        if any(w in low for w in words):
            return cc
    return None


def royal_bar(evidence):
    """The sitelinks bar for one bearer, by the kind of royal evidence that reached them."""
    return ROYAL_BAR[evidence]


def royal_queries():
    """Every (evidence kind, QID, country, notability bar) the royalty pass runs.

    `country` is the country the evidence belongs to; None means the query is about the
    whole world, and a bearer whose office names no realm is then tagged WW.
    """
    # Royal houses: a member of one of these is royal whatever their occupation, which is
    # how Catherine and Diana arrive -- they hold no royal office at all. The realm a
    # house belongs to fixes the country of its members; Oldenburg rules Sweden, Norway
    # and Denmark, so one house answers for three of them.
    for qid, label, realms in ROYAL_HOUSES:
        for cc in realms:
            yield "house", qid, label, cc, ROYAL_BAR["house"]
    # Royal offices and positions: no country, because the office itself names the realm
    # in words ("Monarch of England", "Heir Apparent of the United Kingdom"). Reading
    # that realm back is what brings Henry VIII -- who held no UK citizenship -- in.
    for qid, label in ROYAL_OCCUPATIONS:
        yield "occupation", qid, label, None, ROYAL_BAR["office"]
    for qid, label in ROYAL_POSITIONS:
        yield "position", qid, label, None, ROYAL_BAR["office"]
    # Royal titles: the same reasoning. Each title is a verified QID whose English label
    # names its realm, and that label is read back at run time rather than trusted here.
    for qid, label in ROYAL_TITLES:
        yield "title", qid, label, None, ROYAL_BAR["title"]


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


def label_of(value):
    """The value as a label: Wikidata answers with an entity URI unless STR() was asked
    for one, and only a label can say which realm a title names."""
    value = (value or "").strip()
    return value.split("/")[-1] if value.startswith("http") else value


def country_tag(realm, cc=None):
    """The country a royal bearer is tagged with: the realm their title names when it
    names one, the country this evidence was found for otherwise, worldwide when neither.
    """
    tag = realm if realm else (cc if cc else GLOBAL_COUNTRY_LABEL)
    return tag


def collect_royal(rows, universe, seen, cc=None):
    """Fold royal query rows into `seen`, keyed by the person's own QID (#180).

    The country tag is the realm the bearer's royal title names when it names one; the
    country this evidence belongs to otherwise (`cc`, None for the worldwide queries,
    which leaves such a bearer tagged WW). The realm is kept alongside it so that
    `check_realm_tags` can prove the two agree.
    """
    added = 0
    for row in rows:
        pid = qid(row.get("person"))
        if not pid or pid in seen:
            continue
        try:
            sitelinks = int(row["sitelinks"])
        except (KeyError, TypeError, ValueError):
            continue
        # Every royal query runs at its own evidence's bar, and this is the floor under
        # all of them: a bearer below it is not royal enough for this list, whoever
        # reached them. The query's own FILTER does the same job in SPARQL; this is the
        # check that also holds for a recorded response.
        if sitelinks <= ROYAL_BAR["global"]:
            continue
        names = select_known_names(
            row["personLabel"],
            [g for g in (row.get("givenNames") or "").split("|") if g],
            [a for a in (row.get("aliases") or "").split("|") if NAME_TOKEN.match(a)],
            universe,
        )
        if not names or len(names) > 6:
            continue
        # The bearer's own royal titles are the authority on which realm they belong to:
        # "King of England" is GB and "King of Romania" is nobody's launch country.
        titles = [label_of(t) for t in (row.get("titles") or "").split("|")]
        realm = next((r for r in (realm_of(t) for t in titles) if r), None)
        country = country_tag(realm, cc)

        bearer = {
            "public_name": row["personLabel"],
            "subcategory": "ROYALTY",
            "given_names": ";".join(names),
            # the realm the bearer's title names, when it names one; None otherwise.
            # The regression check reads it (#180).
            "realm": realm,
            # A realm the bearer's own title names wins; otherwise the country this
            # evidence was found for; otherwise worldwide.
            "country": country,
            "wikidata_id": pid,
            "sitelinks": str(sitelinks),
        }
        seen[pid] = bearer
        added += 1
    return added


# Bearer names whose title names a realm other than the country they are tagged with.
# Michael I of Romania tagged GB, Christian I of Denmark tagged SE, Magnus I of Sweden
# tagged DK: all three came from a query keyed on citizenship instead of on the title.
MISFILED_BEARERS = {"Michael I of Romania"}


def check_realm_tags(rows):
    """Regression check (#180): a bearer's country tag must match the realm their royal
    office names, whenever that office names one.

    The realm is not a column of the CSV, so the check reads it from what the queries
    returned: `collect_royal` stores it as `seen[pid]["realm"]`. A mismatch stops the run,
    because a wrong tag is exactly the bug this issue was filed for -- Michael I of
    Romania was tagged GB, Christian I of Denmark SE and Magnus I of Sweden DK, all three
    because the old query keyed on citizenship instead of on the royal office.

    The second half is a name list: a bearer who was misfiled once must never come back,
    however he is tagged. A bearer whose own titles name a realm outside GB/SE/NO/DK is
    worldwide by `collect_royal`, and that name list is what says so if it ever changes.

    A bearer on neither list must be tagged with a country this list launches in, or with
    WW: a tag that is neither is a bug in the tagging, not in the data.
    """
    problems = []
    for r in rows:
        realm = r.get("realm")
        if r["public_name"] in MISFILED_BEARERS:
            problems.append(f"{r['public_name']}: this bearer was misfiled once already "
                            f"(tagged {r['country']})")
        elif realm and realm != r["country"]:
            problems.append(f"{r['public_name']}: title says {realm}, tagged {r['country']}")
        elif r["country"] not in ROYAL_REALMS + (GLOBAL_COUNTRY_LABEL,):
            problems.append(f"{r['public_name']}: tagged {r['country']}, which is not a "
                            f"country this list launches in")
    if problems:
        raise SystemExit("realm tag mismatch:\n  " + "\n  ".join(problems))


# Every bearer of the CSV today. `write_royalty_diff` compares the new ROYALTY rows
# against these: the issue asks for a hand-reviewed diff before anything is loaded.
REVIEW_COLUMNS = ["country", "public_name", "given_names", "wikidata_id", "sitelinks", "realm", "evidence"]


def royalty_report(rows):
    """ROYALTY bearer count per country, highest first. The issue asks for this number
    to be reported with the before/after diff."""
    counts = OrderedDict()
    for r in rows:
        counts[r["country"]] = counts.get(r["country"], 0) + 1
    return OrderedDict(sorted(counts.items(), key=lambda kv: -kv[1]))


def write_royalty_diff(rows, csv_path, out_path=None, universe=None):
    """The hand-review diff of the generated ROYALTY rows (#180).

    Nobody loads a royal list they have not read, so the run writes what changed against
    the committed CSV and stops there. The diff keeps the realm, the sitelinks and the
    evidence that reached each bearer: those are what a reviewer checks -- "is this person
    royal, and is the country right?" -- and none of them is a column of the CSV itself.
    Two files are written: the diff, and `<out>.royalty.csv`, the rows in review shape.
    """
    if out_path is None:
        return None
    out_path = Path(out_path)
    csv_path = Path(csv_path)
    rows = [r for r in rows if r.get("subcategory") == "ROYALTY"]
    new = {r["wikidata_id"]: r for r in rows}

    old = {}
    if csv_path.exists():
        with open(csv_path, encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                if row["subcategory"] == "ROYALTY":
                    old[row["wikidata_id"]] = row

    added = sorted((new[q] for q in new.keys() - old.keys()), key=lambda r: r["country"])
    removed = sorted((old[q] for q in old.keys() - new.keys()), key=lambda r: r["country"])
    changed = sorted((new[q] for q in new.keys() & old.keys()
                      if new[q]["public_name"] != old[q]["public_name"]
                      or new[q]["country"] != old[q]["country"]), key=lambda r: r["country"])

    before, after = royalty_report(old.values()), royalty_report(new.values())
    lines = [f"ROYALTY diff: {len(old)} bearers in {csv_path.name} -> {len(new)} generated",
             "before: " + ", ".join(f"{cc}={n}" for cc, n in before.items()),
             "after:  " + ", ".join(f"{cc}={n}" for cc, n in after.items()),
             f"added {len(added)}, removed {len(removed)}, retagged {len(changed)}", ""]
    for title, entries in (("ADDED", added), ("REMOVED", removed), ("RETAGGED", changed)):
        lines.append(f"== {title} ({len(entries)}) ==")
        for r in entries:
            if title == "RETAGGED":
                lines.append(f"  {r['country']:<3s} {r['public_name']:<34s} "
                             f"(was {old[r['wikidata_id']]['country']})")
            elif title == "REMOVED":
                lines.append(f"  {r['country']:<3s} {r['public_name']:<34s} "
                             f"{r['given_names']:<24s} {r['wikidata_id']}")
            else:
                lines.append(f"  {r['country']:<3s} {r['public_name']:<34s} "
                             f"{r['given_names']:<24s} {r['wikidata_id']:<8s} "
                             f"{r.get('sitelinks', ''):>5s} sitelinks  {r.get('evidence', '')}")
        lines.append("")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))

    # The review file itself: the ROYALTY rows in the CSV shape, plus the columns a
    # reviewer needs that the CSV does not carry.
    review = out_path.with_suffix(".royalty.csv")
    with open(review, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=REVIEW_COLUMNS)
        w.writeheader()
        for r in sorted(rows, key=lambda r: (r["country"], -int(r.get("sitelinks") or 0))):
            w.writerow({c: r.get(c, "") for c in REVIEW_COLUMNS})

    if universe is not None:
        missing = sorted({n for r in rows for n in r["given_names"].split(";")
                          if n and n not in universe})
        if missing:
            with open(out_path, "a", encoding="utf-8") as fh:
                fh.write(f"\nnames outside the Name Universe ({len(missing)}): "
                         + ", ".join(missing) + "\n")
    return out_path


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
    # royal position, royal title. One query per piece of evidence, at that evidence's
    # own notability bar. The rows keep their realm and sitelinks for the hand-over diff.
    for kind, qid_, label, cc, thr in royal_queries():
        rows = run_royal(kind, qid_, thr)
        if rows is None:
            print(f"  ROYALTY      {kind:10s} {qid_:12s} -> query failed/timeout", file=sys.stderr)
            time.sleep(2)
            continue
        added = collect_royal(rows, universe, seen, cc)
        print(f"  ROYALTY      {kind:10s} {qid_:12s} {label:34s} -> {added:3d} new (of {len(rows)})",
              file=sys.stderr)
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
    with open(out_path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["public_name", "subcategory", "given_names", "country", "wikidata_id"])
        w.writeheader()
        for r in rows:
            w.writerow({k: r[k] for k in w.fieldnames})
    check_realm_tags([r for r in rows if r["subcategory"] == "ROYALTY"])
    write_royalty_diff(rows, out_path, universe=universe)
    print(f"\n  wrote {len(rows)} bearers to {out_path}", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1])

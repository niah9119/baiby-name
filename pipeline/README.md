# BaibyName Pipeline

An offline import pipeline that turns official statistics into database rows.

## Project Structure

```
pipeline/
├── requirements.txt    # Python dependencies
├── README.md           # This file
├── pipeline/               # Pipeline code
│   ├── __init__.py
│   ├── fetch.py            # Fetch USA (SSA) source data
│   ├── fetch_ons.py        # Fetch England and Wales (ONS) workbook
│   ├── fetch_scb.py        # Fetch Sweden (SCB) PxWeb table
│   ├── fetch_ssb.py        # Fetch Norway (SSB) series
│   ├── fetch_dst.py        # Fetch Denmark (DST) HTML files
│   ├── normalize.py        # SSA text files  -> canonical CSV
│   ├── normalize_ons.py    # ONS xlsx        -> canonical CSV
│   ├── normalize_scb.py    # SCB PxWeb json   -> canonical CSV
│   ├── normalize_ssb.py    # SSB json-stat2  -> canonical CSV
│   ├── normalize_dst.py    # DST HTML        -> canonical CSV
│   ├── select_names.py     # Choose the most common names for descriptions
│   ├── fetch_wiktionary.py # Origin facts for a name, from Wiktionary
│   ├── draft_descriptions.py # Draft origin and meaning texts for review
│   ├── review_descriptions.py # Sample, error rate and reviewed load of drafts
│   ├── review_sample_page.py # Check a sample in the browser
│   ├── load.py             # Load into PostgreSQL (idempotent)
│   └── config.py           # Configuration
└── tests/                  # Tests
    ├── __init__.py
    ├── test_pipeline.py
    ├── test_fetch_ons.py
    ├── test_fetch_scb.py
    ├── test_fetch_ssb.py
    ├── test_normalize_scb.py
    ├── test_normalize_ssb.py
    ├── test_fetch_dst.py
    ├── test_normalize_dst.py
    ├── test_fetch_ons.py
    └── test_normalize_ons.py
```

## Requirements

- Python 3.11+
- PostgreSQL database (running locally or remote)

## Setup

```bash
cd pipeline
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Configuration

Set the following environment variables:

```bash
export DATABASE_URL="postgresql://user:password@localhost:5432/baibyname"
export SSA_DATA_DIR="/path/to/cache/ssa/data"  # Optional, defaults to pipeline/data/ssa
export SCB_DATA_DIR="/path/to/cache/scb/data"  # Optional, defaults to pipeline/data/scb
export SSB_DATA_DIR="/path/to/cache/ssb/data"  # Optional, defaults to pipeline/data/ssb
```

## Usage

### USA (SSA) Importer

Fetch the SSA national baby names dataset (yearly files back to 1880):

```bash
python -m pipeline.fetch
```

**Manual Download Required**: The SSA website blocks scripted downloads due to
bot detection (403 Forbidden). To run the pipeline with real data:

1. **Download the archive manually** using a browser:
   - Visit https://www.ssa.gov/oact/babynames/names.zip
   - Download the `names.zip` archive (7.8 MB, ~147 files)

2. **Extract to your data directory**:
   ```bash
   # Default location (pipeline/data/ssa/raw/)
   unzip names.zip pipeline/data/ssa/raw/

   # Or specify custom location
   unzip names.zip /custom/path/to/ssa/raw/
   ```

3. **Verify extraction**:
   ```bash
   ls pipeline/data/ssa/raw/yob*.txt | wc -l
   # Should show 146+ files (yob1880.txt through yob2025.txt)
   ```

The pipeline will automatically use local files or the local archive when present,
skipping the network attempt entirely.

### Sweden (SCB) Importer

Source: Statistics Sweden's PxWeb table **BE0001Nyfodda**, *"Nyfödda, tilltalsnamn
efter namngivningsår och kön. År 1998 - 2022"*, over the PxWeb API:

```
https://api.scb.se/OV0104/v1/doris/sv/ssd/BE/BE0001/BE0001D/BE0001Nyfodda
```

Licence **CC0** (https://www.scb.se/vara-tjanster/oppna-data/). Credit "Källa: SCB" anyway.

```bash
python -m pipeline.fetch_scb          # GETs the metadata, then POSTs 1,000-name chunks;
                                      # responses cached under data/scb/raw/pxweb/
```

**Coverage and limits** — every registered spelling, not a top list:

| | |
|---|---|
| Years | **1998–2022** only |
| Depth | **All names above the threshold**: ≥ 10 bearers per year/sex in 1998–2003 (about 700 names/year), ≥ 2 from 2004 (3,000–5,000 names/year) |
| Name codes | 13,135 (`Tilltalsnamn`; the code IS the name, e.g. `Oskar`) |
| Sex | `Kon` 1 = pojkar → Boy, 2 = flickor → Girl |

**Five things about the API that matter** (all verified against the live endpoint):

1. **The name list must come from the metadata.** GET the table URL: the `Tilltalsnamn`
   variable lists every code. One unknown name in a POST fails the whole request (400).
2. **No `*` in the item filters.** Each dimension needs an explicit list; `"*"` is a 400.
3. **Suppressed cells.** Below the threshold a cell is `..`; in json-stat2 it arrives as
   `null`. Skip them — never store them as 0.
4. **Spellings are separate**: Oscar and Oskar, Mohamed and Mohammed are distinct names
   ("Ingen namnsammanlagning"), unlike the old top-100 workbook. å, ä and ö pass through
   unchanged (json-stat2 is UTF-8; the CSV format would be Windows-1252).
5. **Keep chunks small.** 1,000 names (both sexes, 25 years) take about 3 seconds; 2,900
   names hung for minutes. The fetch sends one chunk at a time with a 1 s pause (the API
   allows 30 calls per 10 s), about a minute in all.

A cached chunk is reused only when it holds exactly the names and years the metadata lists,
and the normalizer refuses an incomplete cache: a missing chunk would also make every rank
wrong. `--force` downloads everything again.

**SCB has stopped the name statistics**: 2022 is the last year. Children born 2021
onwards are in Skatteverket's statistics portal (an interactive Qlik app, no export or
API found). If an export or API ever turns up, that is where a follow-up would come from.

Ranks are not in the source; the normalizer computes them per year and sex from the
counts, ties sharing a rank, as for Norway.

The old top-100 workbook ("Namn – nyfödda flickor och pojkar 1998–2021", marked
"uppdateras ej") is no longer used: it held only 363 distinct names and stopped in
2021. The parser was removed with it.

**Replacing the workbook's rows.** `pipeline.load` skips rows that already exist, and the
workbook merged spellings: its Oscar in 1998 (1,184) is Oscar (639) plus Oskar (545) here. A
database that still has the workbook's rows must have them deleted first, or the two
sources mix:

```bash
psql "$DATABASE_URL" -c "DELETE FROM name_stat USING country WHERE country.id = name_stat.country_id AND country.code = 'SE'"
python -m pipeline.load --csv data/output/scb_canonical.csv
```

### Norway (SSB) Importer

Source: Statistics Norway table **10467**, *"Born persons, by girls' name and boys' name"*,
over the public PxWeb API. No bot-blocking, no manual step.

```bash
python -m pipeline.fetch_ssb          # downloads unless a local copy exists
```

The whole series arrives in **one POST** (~3.9 MB). Selecting only `ContentsCode` leaves
`Fornavn` and `Tid` unfiltered, which returns every name for every year — there is no need
to page over years or batch by name:

```json
{"query":[{"code":"ContentsCode","selection":{"filter":"item","values":["Personer"]}}],
 "response":{"format":"json-stat2"}}
```

**Two encoding details that fail silently if mishandled:**

1. **There is no sex dimension.** Sex is the first character of the `Fornavn` code —
   `1` girls, `2` boys (`1EMMA`, `2JAKOB`). Ignore it and the sexes merge into one series.
2. **Codes are ASCII-only.** `Z2` stands for `Ø` and `Z3` for `Å`, so `1BJZ2RG` is *Bjørg*.
   Always take the display name from `dimension.Fornavn.category.label[code]`; deriving it
   from the code stores `BJZ2RG`. At least 72 names are affected.

Both are covered by tests that fail if the behaviour regresses.

**Coverage:** the `Tid` dimension advertises 1880–2025, but every cell before **1945** is
null — the data genuinely starts in 1945. Ranks are not published, so they are computed per
year and sex from the counts, with ties sharing a rank.

The table includes only names borne by **at least 200 living people** ("Name list include
first name used by at least 200 persons previous year"), and counts under 4 are hidden. That
is why Norway has just 1,969 names, and why new, rare names never appear. It is still the
best source SSB has.

### Denmark (DST) Importer

Source: Statistics Denmark (DST) AJAX endpoint, which returns HTML tables of top-50
(first 25 for 1985-1992) newborn names per sex, from 1985 to the present.

```bash
python -m pipeline.fetch_dst          # fetches all years, uses local copies when available
python -m pipeline.normalize_dst    # convert HTML to canonical CSV
```

**The endpoint:** DST's name statistics are available via an AJAX call:

    https://www.dst.dk/DstDk-Global/sider/ajax.aspx?controlid=%7BE53ECEF3-D45A-4245-9544-1DE42E43A5D6%7D

The POST parameter `p1` uses a year-dependent suffix:
- 1985–1999: suffix `_1` (e.g., `p1=1985_1`)
- 2000–2025: suffix `_2` (e.g., `p1=2024_2`)

Using the wrong suffix returns an empty page.

**Coverage and limits** — narrowest of the four countries:

| | |
|---|---|
| Years | **1985–2025** only |
| Depth | **Top 25** per year/sex (1985-1992), **top 50** per year/sex (1993-2025) |
| Total rows | **3,700** (41 years × 90.2 avg/year) |

For comparison: USA all names from 1880, Norway 1,969 names from 1945, Sweden
every spelling above SCB's threshold from 1998. DST's top-50 limitation is the source's
design, not an importer constraint.

**Parsing notes:**
- Two tables per year: `<caption>Pigenavne</caption>` (girls) and
  `<caption>Drengenavne</caption>` (boys)
- Ranks are provided (`Nr` column) — do not compute them
- Ignore the `Pr. 1 000` column; the canonical CSV has no field for it
- Danish names contain æ, ø, å — they are preserved in parsing

### Stage 2: Normalize to Canonical CSV

Convert raw data to the canonical format (`name, country, sex, year, count, rank`):

```bash
# USA (SSA) — plain-text yearly files
python -m pipeline.normalize --input-dir data/ssa/raw --output data/output/names_canonical.csv

# Sweden (SCB) — one cached PxWeb chunk response per 1,000 names
python -m pipeline.normalize_scb --output data/output/scb_canonical.csv

# Norway (SSB) — json-stat2 payload
python -m pipeline.normalize_ssb \
    --input-file data/ssb/raw/ssb-10467-all.json \
    --output data/output/ssb_canonical.csv

# Denmark (DST) — HTML files
python -m pipeline.normalize_dst --output data/output/dst_canonical.csv

# England and Wales (ONS) — Excel workbook, so a separate normalizer
python -m pipeline.normalize_ons \
    --input-file data/ons/raw/ons-babynames-1996-2025.xlsx \
    --output data/output/ons_canonical.csv
```

All five importers emit the same canonical columns, so `pipeline.load` handles them all.

### Stage 3: Load into PostgreSQL

Load the canonical CSV into the database (idempotent - safe to re-run):

```bash
python -m pipeline.load
```

### Generating Famous Bearers

```bash
python -m pipeline.generate_famous_bearers pipeline/data/famous_bearers/famous_bearers.csv --royalty-only
```

This reads Wikidata and rewrites the CSV; it never touches the database. `--royalty-only`
replaces the ROYALTY rows and keeps the others as they are. Leave it out to regenerate
everything. It needs the canonical statistics CSVs in `data/output/`, because bearers are
linked only to names in the Name Universe.

Royals are selected by position or title (P39/P97), royal house (P53) or, for monarchs outside
the launch countries, occupation (P106). The list, with the notability bar of each entry, is
`ROYAL_EVIDENCE` in the module. A royal's country is the realm in their name when it says one
("Christian I of Denmark"), otherwise the realm of the entry that found them; England and
Scotland count as GB.

The run also writes `famous_bearers.royalty-diff.txt` next to the CSV (not committed): who was
added, removed or changed, and why each new bearer is there. Review it before loading.

### Loading Famous Bearers

The famous bearers CSV can be loaded separately using the same `pipeline.load` module.
This is useful when you want to load bearers after the name statistics are already in the database:

```bash
python -m pipeline.load --csv pipeline/data/famous_bearers/famous_bearers.csv
```

The famous bearers loader:
- Matches existing bearers on `wikidata_id`, not on `public_name`
- Links bearers to given names that already exist in the database
- Reports counts of bearers and links created/skipped
- **Fails with exit code 1** if any names in the CSV cannot be resolved to the `given_name` table

This ensures data integrity: a bearer can only be linked to names that exist in your name universe.

### Drafting Origin and Meaning Texts

Writes short texts about where names come from to `data/descriptions/drafts.jsonl`, for a
human to review. It never touches the database: ADR 0001 requires a reviewed import.

```bash
# A few names, to check the output
python -m pipeline.draft_descriptions Niclas Emma "D'Angelo"

# The 2,000 most common names
python -m pipeline.draft_descriptions
```

It needs an OpenAI-compatible LLM server, set with `LLM_ENDPOINT` (default
`http://localhost:8000/v1/chat/completions`) and `LLM_MODEL` (default `qwen4-35b-a3b`).

- **Names** come from the `*_canonical.csv` files (`--stats-dir`, default `data/output`),
  counting years from 1980. They are ranked within each country and sex, never by raw count,
  so the USA does not crowd out Denmark.
- **Facts** come only from entries English Wiktionary labels as given names, in the languages
  of the five countries. "Variant of Niklas" is followed to Niklas. If that gives no meaning,
  the entry in the original language is read too: Siri, Sigrid, then Old Norse Sigríðr.
  Wikidata is not used: its given-name items hold links between names but no etymology.
- **The meaning** must be in the text if the facts give one. If Wiktionary gives none, the text
  is drafted without it and the record has `has_meaning: false`. The run reports how many.
- **Drafts** are rejected if they contain a name, number or quoted meaning that is not in the
  facts. That does not catch a false sentence made of true words, so review is still needed.
- **Names without a stated origin are skipped** with a reason, and the LLM is not called.
- **Time:** Wiktionary allows 15-20 requests a minute, so the step sends one every 4 seconds
  and the full run takes several hours. Pages are cached in `data/wiktionary/raw`. A network
  or LLM failure stops the run; start it again and it continues where it stopped.
  `--redo` replaces existing records, except approved and rejected ones.
- **Identification:** Wikimedia asks clients to identify themselves. Set
  `WIKIMEDIA_USER_AGENT` to add contact details; do not commit them.

Wiktionary text is [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/), so the
texts are too: credit the source and share them under the same licence. Every record keeps
the permanent link and licence (`source_url`, `source_licence`) for the page to show.

### Reviewing and Loading Origin and Meaning Texts

This is the import step ADR 0001 requires: no LLM-written text reaches the database until a
person has approved it. `pipeline.review_descriptions` works on `data/descriptions/drafts.jsonl`
(`--drafts` to use another file) and only `load` touches the database.

**1. Pick a sample and check it against an independent source.**

```bash
python -m pipeline.review_descriptions select-sample --count 100 --seed 1 \
    --output data/descriptions/sample-1.json
```

Each entry has the text, the Wiktionary facts and link it was written from, and two fields to
fill in: `verdict`, which must be `"correct"` or `"wrong"`, and an optional `note`. A text that
is partly wrong is wrong. The same seed and drafts give the same sample. An existing file is
never overwritten, so verdicts can't be lost by running the command again.

Fill it in with an editor, or one text at a time in the browser. Each answer is saved to the
file at once, so you can stop and continue later:

```bash
python -m pipeline.review_sample_page --sample data/descriptions/sample-1.json
```

The page is only reachable from the computer it runs on. From another computer, forward the
port with `ssh -L 8765:127.0.0.1:8765 user@host` and open <http://localhost:8765/> there.

**2. Report the error rate.**

```bash
python -m pipeline.review_descriptions error-rate --sample data/descriptions/sample-1.json
```

```
Checked 100 of 100: 97 correct, 3 wrong.
Error rate: 3.0% (95% confidence interval 1.0% - 8.5%).
```

Any other verdict is an error, so a typo can't make the rate look better. Record the rate on
the tracking issue and decide whether it is good enough. If not, fix the drafting step and
draft again before going on.

**3. Decide.**

```bash
python -m pipeline.review_descriptions apply-sample --sample data/descriptions/sample-1.json
python -m pipeline.review_descriptions approve-rest --sample data/descriptions/sample-1.json
```

`apply-sample` approves the texts marked correct and rejects those marked wrong. `approve-rest`
approves **every** remaining draft without anyone reading it, so run it only if the error rate
is good enough. It refuses while a sampled text is unchecked or undecided, and notes the
sample's result on each record it approves.

Set or change the decision for single names with `decide`:

```bash
python -m pipeline.review_descriptions decide reject Elsa Marie --note "wrong origin"
```

`decide draft Elsa` takes a decision back. That is also how to have a rejected text drafted
again: `draft_descriptions --redo` leaves approved and rejected records alone.

**4. Load the approved texts.**

```bash
export DATABASE_URL="postgresql://user:password@localhost:5432/baibyname"
python -m pipeline.review_descriptions load
```

```
Loaded 1764 new, 0 overwritten, 0 removed.
Skipped 234 not approved, 0 already loaded.
Unmatched, no such name in given_name: 2 - Xyz, Qwe
```

- Everything is loaded in one transaction: if anything fails, the database is unchanged.
- Loading again adds nothing. If the database has another version of a text, it is kept and
  reported; `--overwrite` replaces it.
- Names missing from `given_name` are reported, never created.
- `reviewed_at` is the time of the decision, not of the load.
- A text rejected after it was loaded stays on the site and is reported. `--remove-rejected`
  deletes it.

## Real Download Row Counts

When processing the complete SSA archive, here are the actual row counts:

| Year | Names in yob{year}.txt | Rows after normalize | Notes |
|------|-----------------------|---------------------|-------|
| 1880 | 2,000 | 2,000 | First year in dataset |
| 1920 | 10,756 | 10,756 | |
| 2023 | 31,830 | 31,830 | |

After loading all 146 years into the database:
- Total rows in `name_stat`: 2,181,032
- Unique names: 105,966
- Year range: 1880 - 2025

### Sweden (SCB) row counts

From the full BE0001Nyfodda table (14 chunk responses plus the metadata):

| | |
|---|---|
| Rows in canonical CSV | **85,058** |
| Distinct names | **12,842** (of 13,135 codes; 293 never reached the threshold) |
| Year range | 1998 – 2022 |
| Split | Girl 7,000 names / Boy 6,311 names |

The table covers 13,135 codes x 2 sexes x 25 years = 656,750 cells; 571,692 of them are
suppressed (`..` / null) because the name was below the threshold that year.

Spot checks (count, rank in that year):

| name | sex | 1998 | 2022 |
|---|---|---|---|
| Oskar | Boy | 545, rank 22 | 165, rank 74 |
| Oscar | Boy | 639, rank 16 | 322, rank 33 |
| Gustaf | Boy | 155, rank 70 | 27, rank 308 |
| Olof | Boy | 76, rank 99 | 73, rank 141 |
| Estelle | Girl | — (below threshold) | 74, rank 136 |
| Astrid | Girl | 101, rank 94 | 603, rank 1 |
| Noah | Boy | 54, rank 121 | 624, rank 4 |

All 363 names of the old top-100 workbook are present. The top names are largely the same,
but counts and ranks differ because the workbook merged spellings and this table does not:

| | this table | workbook |
|---|---|---|
| Boys 1998 | Simon, Anton, Alexander, Erik | Filip, Erik, Oscar, Simon |
| Girls 1998 | Emma, Julia, Amanda, Elin | Emma, Julia, Elin, Amanda |
| Boys 2021 | William, Noah, Hugo, Liam | Noah, William, Liam, Hugo |
| Girls 2021 | Alice, Alma, Selma, Elsa | Alice, Maja, Vera, Alma |

### Idempotency Verification

Running each load twice with the same data produces:

| dataset | Load | Inserted | Skipped | Total in DB |
|---|------|----------|---------|-------------|
| USA (SSA) | First | 2,181,032 | 0 | 2,181,032 |
| USA (SSA) | Second | 0 | 2,181,032 | 2,181,032 |
| Sweden (SCB) | First | 85,058 | 0 | 85,058 |
| Sweden (SCB) | Second | 0 | 85,058 | 85,058 |
| Norway (SSB) | First | 91,581 | 0 | 91,581 |
| Norway (SSB) | Second | 0 | 91,581 | 91,581 |
| England and Wales (ONS) | First | 363,707 | 0 | 363,707 |
| England and Wales (ONS) | Second | 0 | 363,707 | 363,707 |

Re-running does not duplicate rows.

### Norway (SSB) row counts

From the full table 10467 payload (3,911,217 bytes):

| | |
|---|---|
| Rows in canonical CSV | **91,581** |
| Distinct names | **1,969** |
| Year range | 1945 – 2025 |
| Split | Girl 46,803 / Boy 44,778 |

The payload holds 288,204 cells (1,974 codes x 146 years); the rest are null because a name
has no entry for years it was not registered, and every cell before 1945 is null.

### England and Wales (ONS) row counts

From the real workbook (`ons-babynames-1996-2025.xlsx`, 11,972,259 bytes):

| | |
|---|---|
| Rows in canonical CSV | **363,707** |
| Distinct names | **39,478** |
| Year range | 1996 – 2025 |
| Split | Girl 200,932 / Boy 162,775 |

The workbook has a "wide" format with one row per name and pairs of rank/count columns
for each year (30 years: 2025 down to 1996). Ranks are published, so they are used directly
without recomputation. Suppressed values (`[x]`) are skipped entirely.

Spot check read back from the database:

| name | sex | year | count | rank |
|---|---|---|---|---|
| Emma | Girl | 2024 | 379 | 1 |
| Nora | Girl | 2024 | 366 | 2 |
| Jakob | Boy | 2024 | 261 | 14 |

Diacritics survive the round trip — `Bjørg` (678, 1945), `Åse` (304), `Annbjørg` (35) are
stored accented, not as their `Z2`/`Z3` codes.

## Idempotency

Loading is idempotent. Re-running the load step will:
- Not duplicate rows
- Update existing records if the data changes
- Skip records that are already present

## Running Tests

```bash
source .venv/bin/activate
pytest tests/
```

## Canonical CSV Contract

**Sex Vocabulary**:
The `sex` column in all canonical CSV files must use exactly one vocabulary: **`Boy`** and **`Girl`**.
All five importers (SSA, SCB, SSB, DST, ONS) must normalize to this vocabulary:
- SSA (USA) uses `M`/`F` internally and maps to `Boy`/`Girl`
- SCB (Sweden), SSB (Norway), DST (Denmark), and ONS (England and Wales) all use `Boy`/`Girl` directly

This contract ensures a consistent display vocabulary across the UI, where sex filters always show two buttons regardless of source.

## Canonical CSV Format

```
name,country,sex,year,count,rank
```

- `name`: The given name (string)
- `country`: ISO 3166-1 alpha-2 country code (e.g., "US" for USA, "SE" for Sweden)
- `sex`: "Boy" or "Girl"
- `year`: The year (integer)
- `count`: Number of babies with this name (integer)
- `rank`: Ranking within that year and sex (integer)

## Country Code Reference

| Code | Country | Data Source |
|------|---------|-------------|
| US | USA | SSA (Social Security Administration), 1880-2025, all names |
| SE | Sweden | SCB (Statistics Sweden) PxWeb BE0001Nyfodda, 1998-2022, all names above the threshold |
| NO | Norway | SSB (Statistics Norway), 1945-2025, 1,969 names |
| DK | Denmark | DST (Statistics Denmark), 1985-2025, top 25 then top 50/year/sex |
| GB | England and Wales | ONS (Office for National Statistics), 1996-2025, all names |

## England and Wales (ONS) Importer

Source: The Office for National Statistics publishes baby names for England and Wales
as a single Excel workbook covering 1996-2025. The file is served over plain HTTP with
no bot-blocking.

```
https://www.ons.gov.uk/file?uri=/peoplepopulationandcommunity/birthsdeathsandmarriages/livebirths/datasets/babynamesinenglandandwalesfrom1996/1996to2025/babynames1996to2025.xlsx
```

That URL returns the `.xlsx` itself (11,972,259 bytes), not an HTML page.

```bash
python -m pipeline.fetch_ons          # downloads unless a local copy exists
```

**Coverage and limits:**

| | |
|---|---|
| Years | **1996–2025** (30 years) |
| Depth | **All names** (not just top 100) |
| Sheets | 5: `Cover_sheet`, `Contents`, `Notes`, `Table_1` (girls), `Table_2` (boys) |

**Sheet layout:**

The workbook has a "wide" format with one row per name and pairs of rank/count columns
for each year:

```
Row 5 (header): Name | 2025 Rank | 2025 Count | 2024 Rank | 2024 Count | ...
Row 6 onward  : Aabidah | 5927 | 3 | 5892 | 3 | 5688 | 3 | [x] | [x] | ...
```

- **Table_1** contains names for baby girls (24,007 rows, covering 1996-2025)
- **Table_2** contains names for baby boys (18,087 rows, covering 1996-2025)

**Three important details:**

1. **`[x]` means suppressed, not zero.** The ONS writes `[x]` where a name is below
   the disclosure threshold for that year. Skip these cells - do not coerce them to 0,
   and do not let them become rows.

2. **Header is on row 5, data starts on row 6.** Rows 1-4 are titles and note markers.

3. **Ranks are provided.** Unlike SSB and SSA, do NOT compute them. Use the published
   rank column for each year.

**Actual row counts:**

| | |
|---|---|
| Rows in canonical CSV | **363,707** |
| Distinct names | **39,478** |
| Year range | 1996 – 2025 |
| Split | Girl 200,932 / Boy 162,775 |

# Lessons

> Moved here from `tasks/lessons.md`. Agents treat `tasks/` as their own scratch space — the
> global CLAUDE.md tells them to write plans there — and the #67 agent deleted this file
> outright. Durable notes live under `docs/`; `tasks/` belongs to whichever agent is running.
> See #73.

Patterns worth not repeating. Each entry: what went wrong, why, and the rule that prevents it.

## A manual requeue must touch the board, not just the label

**What happened.** After rejecting PR #51 I ran `gh issue edit 20 --remove-label ready-for-human
--add-label ready-for-agent` and reported #20 as requeued. It was not: the project board still
showed **In Review**. The user spotted it.

**Why.** Queue labels and the board's Status field are independent — `scripts/ralph/set-status.sh`
says so in its own header, and `agent-loop.sh` calls it on *every* transition for exactly this
reason. Driving the loop by hand skips that call, so the two drift apart silently.

The same gap bit the two issues I filed during the demo: `gh issue create` does not add an issue
to the project, so #52 and #53 were queued and working but invisible on the board.

**Rules.**

- Every manual label change is paired with `./scripts/ralph/set-status.sh N "<Status>"`.
  `ready-for-agent` -> `Ready`, `in-progress` -> `In progress`, `ready-for-human` -> `In review`.
- After `gh issue create`, run `gh project item-add 6 --owner niah9119 --url <issue-url>`, then
  set the status. A new issue is not on the board until you put it there.
- Verify by reading the board back (`gh project item-list 6 --owner niah9119`), not by trusting
  the command that appeared to succeed. `set-status.sh` is best-effort and **exits 0 on every
  failure path** by design, so a warning is easy to miss.

## Don't report state you changed without reading it back

**What happened.** The requeue above, and separately three false negatives from single greps —
an emoji mangled by the shell wrapper, a phrase wrapped across a line, and grepping the
controller when the code lived in the service. The last one led me to tell the user that #10 was
"dead code, never wired up", which was wrong.

**Rule.** For anything reported to the user as done: read the resulting state back through a
different path than the one that wrote it. A command exiting 0 is not evidence of the outcome.
When a grep comes back empty, widen it before concluding absence — check a second spelling, drop
the anchor, or search a wider path.

## Agent PRs: the production code is usually fine, the tests are the hole

**What happened.** Repeatedly. PR #51 is the clearest case: `AdService.hasUserConsent()` returned
`true` on every path with javadoc claiming it checked the database, and all 12 tests passed
because not one of them asserted the gated behaviour. Earlier rounds produced `@DirtiesContext`
misuse, SQLite substitutes for Postgres, a missing `MockHttpSession`, `assertThat(true).isTrue()`,
and `pytest.skip` hiding an untested acceptance criterion.

**Rules.**

- Review the tests before the implementation, and ask what would still pass if the method body
  were replaced by `return true`.
- A test that names a behaviour must assert that behaviour. `adSlotHasReservedDimensions`
  declared two variables, used neither, and asserted an unrelated config lookup.
- Assert on the rendered artefact — HTTP response body, HTML — not on a helper's boolean.
- Watch for unused local variables in tests; they mark where a real assertion was intended.

## Small fixtures hide anything that scales

**What happened.** #13 shipped SEO landing pages and a sitemap that both passed review. With the
real corpus loaded (2.6M rows, ~121k names) `/names/Kim` rendered a 200 KB page of per-year lists
and `/sitemap.xml` emitted 120,909 URLs in one 15.5 MB file — over the protocol's 50,000 cap, so
Google rejects it entirely. Filed as #52 and #53.

**Rule.** Any feature that renders "all names", paginates, or generates a file from the full table
needs a test at realistic scale. Generate the rows in the test; do not commit a large fixture.

## Branches that fork from the same main collide

**What happened.** `issue-20` forked at #13, before #10 merged, and independently created
`BrowseController`, `BrowseService`, `FilterState` and `browse.html` — all of which #10 also
created. Hence PR #51's `+1460 -0`. Its `BrowseService` lacked #10's `setNameStats` batch load, so
merging it would have reintroduced `LazyInitializationException` under `open-in-view: false`.

**Rule.** Run the loop `--max 1` and merge before starting the next issue, so each branch forks
from a main that already contains the last one. A larger `--max` is only safe when the queued
issues touch disjoint files, which is hard to guarantee in advance.

## `pgrep -f` matches its own command line

**What happened.** Checking whether the loop and the demo app were running, `pgrep -f
'agent-loop.sh'` and `pgrep -f 'BaibyNameApplication'` both reported a live process when neither
existed. The pattern is a literal substring of the `bash -c` command line that runs the `pgrep`, so
the search matched itself. This produced three wrong readings in one session: a loop reported
running after it had stopped, an app reported running after it was killed, and — worst — a
background waiter whose exit condition was built on the same `pgrep` fired instantly and announced
`LOOP FINISHED` while the loop was still on iteration 1 of 4.

**Rules.**

- Never use `pgrep -f <pattern>` where the pattern is a substring of the invoking command. Prefer a
  fact the grep cannot forge: a listening port (`ss -ltn`), a PID file, or `pgrep -x <exact-name>`.
- To wait for a known process, wait on its PID: `while [ -d /proc/$PID ]; do sleep 60; done`. Read
  the PID from the script's own output (`acquired lock (PID …)`) or its PID file, and verify it
  with `/proc/$PID/cmdline` before trusting the wait.
- A "process is running" check that returns a PID equal to the current shell's child is the
  signature of this bug. Print the matched cmdline whenever the answer is surprising.
- The dangerous form is the negative: a self-matching `pgrep` inside a loop condition makes
  "finished" fire immediately, which reads as success rather than as an error.

## The loop's default scope is a dry-run guard

**What happened.** `./agent-loop.sh --max 4` reported `Queue empty or fully blocked` with four
eligible issues waiting. `SCOPE_LABEL` defaults to `ralph-test`, which is ANDed onto the queue
query so an unscoped invocation can only ever touch throwaway test issues.

**Rule.** Real runs need `--scope ""` explicitly. `scope-label='ralph-test'` in the first line of
the loop output means nothing will be picked up.

## Making a return value truthful breaks callers that relied on it lying

**What happened.** #70 changed `run_agent` to return the agent's real exit status. The call site
invoked it bare under `set -euo pipefail`, so the first genuine crash aborted the whole loop
before the rescue-commit block could run. #120's run died on a router context overflow, the issue
was left labelled `in-progress`, and ~140 lines of uncommitted test work survived only because it
was committed by hand. Filed and fixed as #124.

Before the change the status was always 0, so the bare call was safe by accident. Nobody had to
think about the call site until the value became meaningful.

**Rules.**

- When a function starts returning a non-zero status it never returned before, check every call
  site under the script's own `set -e`. Testing the function in isolation proves nothing about
  what the caller does with a failure.
- Capture with `rc=0; cmd || rc=$?`. Both `cmd || true; rc=$?` and `if ! cmd; then rc=$?; fi`
  silently yield 0 — the first from `true`, the second from the negation. Verify by running the
  snippet with a stub that returns 42.
- A safety mechanism that has never executed is not evidence of anything. The rescue path, the
  crash detector and the tree guard all shipped and all failed on first real use.

## Verify a requested test is possible before demanding it

**What happened.** I asked #120 for a test inserting a third `sex` value to prove the multi-sex
count used union rather than summed semantics. Migration `V5__sex_canonical_constraint.sql` adds
`CHECK (sex IN ('Boy', 'Girl'))`, so such a row cannot exist. The agent burned crashed runs
attempting it, and each attempt was reverted because it could not pass.

**Rules.**

- Before requiring a test for a scenario, confirm the schema and constraints permit that scenario.
  Grep the migrations for a `CHECK` on the column before writing the acceptance criterion.
- When an agent removes a test it previously added, read why before assuming regression. Here the
  agent had reasoned correctly and documented the impossibility in a comment.
- A constraint that makes a bug unreachable is a legitimate answer to "add a test for this bug".

## A Wikidata query that looks right can come back empty — and a QID from memory is not a QID

**What happened.** The #180 royalty rewrite selected royals with

```sparql
?person wdt:P97 wd:Q18810062; wdt:P97 ?t. ?t rdfs:label ?title. FILTER(lang(?title) = "en")
```

and the endpoint answered it with **zero rows**, while the same query with the second
`wdt:P97` moved into a separate `{ ... } UNION { ... }` block returned all 24 monarchs of
England. Nothing in the response says "your OPTIONAL lost rows"; it just answers. The same
issue's own QID list carried `Q116538` as "crown prince" — it is "Kazem Kazemi" — and
`Q2762318` as an occupation, which is the *class* "heir apparent", carried by no person.

**Rules.**

- Verify every QID against the endpoint before using it:
  `SELECT ?i ?l WHERE { VALUES ?i { wd:... } ?i rdfs:label ?l FILTER(lang(?l)="en") }`.
  Write the verified English label next to the QID in the code, so a wrong one is visible.
- When a SPARQL query returns fewer rows than expected, test the shape, not the data: run the
  same BGP on its own, then with the label join, then in a UNION. The public endpoint is a
  Blazegraph proxy and its answer to a multi-pattern BGP is not the answer you designed.
- A pattern written as `?p wdt:P97 wd:X; wdt:P97 ?t. ?t rdfs:label ?l. FILTER(lang(?l)="en")`
  in one group returned nothing; the same three patterns split over a `UNION` returned all of
  them. When a query comes back empty, move the patterns, don't tune the data.
- An empty result is a failure, not a filter. A pass that reports "0 new (of 0 rows)" for a
  query that should have rows has failed; the runner prints the row count per query for that
  reason.

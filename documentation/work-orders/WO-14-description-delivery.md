# WO-14 — description delivery: record the text the model was given about the server

**Issued:** 2027-01-01, spec session, on a request from the uscode-mcp spec session forwarded by the maintainer the same day. **For:** the implementation session. **Spec authority:** `10-harness.md` → "Description delivery" (ruling S22) and → "The wire recorder's recording contract"; `50-drivers.md`; `00-INDEX.md` S7, S10. Files win on conflict. Medium to large.

## Background

Claude Code's documentation says it cuts server instructions and an up-front tool description at 4,096 characters (2,048 before CLI 2.1.296) and a tool description loaded through tool search at 16,384, and that the model sees only the text before the cut. The requesting suite's release run (`uscode-mcp/runs/20261231191122-e69-claude-code`, CLI 2.1.332) served, by the suite's own count, one description of 4,777 characters. No artifact of that run can show what the model received: `api-surface.jsonl` has names and sizes, `available-tools.json` has names only. The suite can therefore not tell a defect in its server's text from a cut made by the host, and neither can this harness.

Two things the spec session read from that run that shape this order. First, all 42 ceiling rows (claude-opus-5) carry a tool named `DeferredToolPlaceholder` on every request, and no floor (crowded) or isolation row does — so whatever deferral machinery exists showed itself on the ceiling cell, not on the crowded one the request points at. Second, the harness sits between server and consumer, so two observation points are not enough: if text is missing on the wire, the record must say whether the host dropped it or this harness never handed it over.

The identifiers in the request are the requesting suite's, not this spec's.

## Deliverables

1. **Three observation points, per row, every driver.** For each tool of the server under test, each `description` inside its `inputSchema` (any depth, addressed by JSON pointer within the schema), and the server's `instructions`: the string as **served** (the server's responses to the harness's own `initialize` and `tools/list`), as **relayed** (what the harness handed the consumer — the proxy's `initialize` and `tools/list` responses for claude-code and codex; the tool definitions and any instructions text the loop scaffold built its request from), and as seen on the **wire** by the recorder. Tools the cell's surface does not expose are listed as `not_exposed` with their served strings and no comparison.
2. **Byte-exact strings with three lengths and a hash.** The JSON string value as decoded, stored so it round-trips exactly — no normalization, trimming, or recomposition anywhere between capture and disk. Lengths in Unicode code points, UTF-16 code units, and UTF-8 bytes. sha256 over the UTF-8 encoding. A string holding a lone surrogate is kept as its JSON escape, marked `lone_surrogate: true`, and hashed over the surrogate-passing encoding.
3. **The comparison, `description-delivery@1`.** Served against relayed, and relayed against wire, per string, with the result vocabulary of the spec section and no other: `identical`, `cut` (position in all three units), `differs` (common-prefix length; for tool and parameter descriptions the later string whole), `absent`, `added`, `not_exposed`, `not_observed`, `error` (exception named). The method is a named, versioned unit with a content hash recorded in every artifact that carries its results, as `answer-coverage@1` is; the spec session pins the hash in `40-instruments.md` on acceptance.
4. **Locating instructions, and any description with no field of its own.** Search the text values of the request's system content and messages for the relayed string: whole, else the longest prefix that occurs (floor 64 characters, or the whole string if shorter), else `absent`. Record each location (system or message index and role, offset, `boundary: end_of_value | mid_value`) and the count of occurrences. Write nothing outside the matched span to any artifact, log, or terminal line. Use the same search for a tool description that appears in no tool array on that driver.
5. **Delivery per tool, from the wire.** `upfront`, `deferred`, and for a deferred tool whose definition later appears, the text as loaded with its first `seq`; if the definition is loaded by a reference the endpoint expands, record the reference and its `seq` and mark the text not observable. Map a wire tool name to the server's tool by the driver's own naming rule, recorded, never by fuzzy matching.
6. **One file per row.** `description-delivery.json` beside `api-surface.jsonl`. Where a string's wire value differs between requests of the row, each distinct version with the `seq` numbers it applies to. Pre-turn requests of a crowded row are requests of the row. Only the server under test: no crowding-server strings.
7. **Summaries.** `meta.json` → `description_delivery`: for each string, the three lengths at each point, delivery, both comparison results, cut position; counts by result with the number of strings compared. `run-manifest.json`, per cell: the same per string, with the number of rows showing each distinct (result, wire length), and the number of rows read. A row without the file (an older harness, or a recording that never ran) is `not recorded` — null with a note, never `identical`.
8. **The run-level finding.** When any string at either hop is `cut`, `absent`, `differs`, `added`, or `error`: an entry in the run manifest naming the strings, cells, hop, and result, and a terminal block at the end of the run and from `report --run-dir`. A served-against-relayed finding is labelled as the harness's own and listed apart from host findings. Rebuildable from rows alone (DR-4). Exit status, checks, slot states, and scoring are unchanged by it.
9. **What must not change.** Nothing in any request the model receives. `CLAUDE_CODE_MAX_MCP_DESCRIPTION_LENGTH` and `ENABLE_TOOL_SEARCH` are not set by the harness. `cell_id` strings and the manifest hash are byte-identical before and after for the same manifest. If the harness's own hop is found to drop or alter a string — the proxy not relaying `instructions`, say — record it and report it; do not fix it under this order (Q14).
10. Unit tests for 1–9 via the fake upstream and a fixture server; `ruff` clean; nothing under `documentation/`.

## Acceptance — observable artifacts

**Fixture servers, harness-owned test assets.** `long`: tool `t_long` with a 5,000-character description; tool `t_short` under 200; tool `t_huge` with 17,000; one parameter of `t_short` with a 5,000-character description; `instructions` of 5,000. `short`: every string under 1,000, `instructions` present. Long strings are position-stamped (no repeated run of 64 characters, so a prefix match has one possible position) and carry at least eight characters outside the Basic Multilingual Plane in their first 200 characters, so the three length units disagree at the limit. Every manifest below declares at least one check and one `answer-coverage@1` measurement (the DR-4 rule).

- (a) **claude-code, `long`, live.** One fresh row at the installed CLI, version recorded. Preregistered P1: `t_long` relayed `identical`, wire `cut` at 4,096. Show `description-delivery.json` whole, the `meta.json` summary, the run-manifest finding, and the terminal block. State which unit the cut position is a round number in.
- (b) **claude-code, `short`, live.** P2: `identical` for every string at both hops; no finding.
- (c) **Parameter descriptions and instructions under claude-code**, from (a): the result for the 5,000-character parameter description and for `instructions`, at each hop, whichever way they fall (P4: no prediction).
- (d) **Loop, `long` and `short`.** Fake upstream for both; one live row on `short` at a pinned endpoint. P3: every description `identical` at both hops; `instructions` `absent` on the wire. The artifact must state at which hop instructions stop — served-to-relayed or relayed-to-wire.
- (e) **Deferred.** One claude-code row in the configuration where the placeholder was seen — claude-opus-5, thinking high, fresh, full surface — against `long`. If any server tool is delivered deferred: its record, the loaded text or the reference, and the result for `t_huge` against the 16,384 figure. If none is: reported as not reached under the harness's default configuration, with the wire evidence (the tool entries' own fields), and nothing forced.
- (f) **codex, `long`, if a codex cell is runnable on this machine;** otherwise the fake-upstream shape and a statement that no live codex row was made.
- (g) **Versions.** A fake-upstream row in which a string's wire value changes between requests: two versions, each with its `seq` list.
- (h) **The no-leak check.** A fake-upstream row whose system text carries a canary string immediately before and immediately after the instructions, and whose conversation carries another: `grep` for each canary over the whole run directory finds none. A fixture request header canary likewise.
- (i) **Four outcomes.** A row with zero readable requests reads `not_observed`; a row whose comparison is made to raise reads `error` with the exception; neither appears as `identical` or `absent` in any summary, and the run still exits as it would have.
- (j) **Identity and pooling.** `cell_id` for every cell of one unchanged manifest, before and after this change, as two lists that `diff` clean; the manifest hash likewise; `report --run-dir` on a run directory from before this change completes, with the summary reading not recorded.
- (k) **Rebuild.** `report --run-dir --overwrite` on a copy of the (a) run reproduces the finding from rows alone.

**Spend cap for the live rows: $3 in total**, stated per row in the report. Prompts for the live rows are the shortest that produce one model request with tools mounted; the answer is not scored.

## Report back

1. Whether claude-code marks a cut — anything after the common prefix — for a tool description (from the artifact) and for instructions (from your own reading of the fixture run's request, described in the report in words; the surrounding text itself stays out of every artifact).
2. Where claude-code places server instructions on the wire (system or a message, and which), and whether the harness proxy relays `instructions` from the server to the consumer at all today.
3. What `DeferredToolPlaceholder` is on the wire: the fields of its entry other than free text (its keys, its `input_schema` shape), on which models and knobs it appears, and whether any server tool entry carries a deferral mark in those rows. This settles Q15's factual half.
4. Whether claude-code alters a tool's `inputSchema` beyond descriptions (keys added or removed), as a yes/no with one example pointer — not ordered as a recording, wanted as a signal.
5. For the loop: whether the scaffold passes server instructions to the model, and whether the OpenAI-shape conversion of a tool definition changes any description.
6. Anything in the request or in this order that the wire makes impossible, said plainly, with what the wire does show.

## Out of scope

Repairing anything found (Q14). Setting or varying the host's limit variables, or forcing tool search on or off. Recording crowding-server strings, tool annotations, titles, or whole schemas. Interview directories: an interview's wire is not recorded under this order. Any change to `loop-scaffold@1`. A check or a gate over these results.

## Status

Issued 2027-01-01. Not started.

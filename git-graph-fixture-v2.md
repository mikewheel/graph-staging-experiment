# Git-Graph Compiler — Test Fixture v2

**Invariant under test (all phases):** after every commit,
`materialize(tree) == incremental graph state`. The oracle (wipe-and-rebuild
from the tree) is the expected value; the incremental compiler is the system
under test. No expected state is ever hand-written.

**Manifest model:** Python classes, one per node type, each carrying up to
three strategies — `label_predicate(file_ctx) -> bool` (stackable),
`identity(file_ctx) -> key` (optional proposal; unanimity rule + repo default),
`edges` (declared rules with policy, layered over auto-hydration).
All strategies must be **pure functions of the tree**. Manifest code lives in
the repo at `manifests/`.

**Repo layout (initial):**

```
manifests/
  people.py        # predicate: file under people/ OR has field 'email'
  teams.py         # predicate: file under teams/
  employees.py     # predicate: has field 'employee_no'  (stacks with Person)
people/
teams/
```

Repo-level default identity: `PathIdentity`. `people.py` proposes
`FieldIdentity("id")` (Phase B runs both regimes; see parametrization note).

---

## Phase A — Core: adds, stitching, deferral (the POC floor)

**A0** — manifests only, no data. Empty graph. Pins the base case and proves
the compiler runs manifest code from the tree.

**A1** — add `people/alice.yaml` (`id: alice`, `email: …`, `team: analytics`)
and `teams/analytics.yaml` (`id: analytics`).
→ `(:Person {key})`, `(:Team)`, one declared `MEMBER_OF` edge.
*Proves: adds; edge stitching with no edge file anywhere.*

**A2** — add `people/bob.yaml` with `team: mna`; no such team exists.
Declared rule has `on_missing: defer`.
→ bob's node lands; edge parked as **pending**; compiler reports 1 pending
obligation. *Proves: out-of-order arrival; pending edges are visible, not
silent.*

**A3** — add `teams/mna.yaml`.
→ pending edge materializes **although bob's file is absent from the diff**.
*Proves: pending index consulted on adds. The first commutation-forcer; a
naive delta-only compiler fails here.*

**A4** — modify alice's `name` property only.
→ single property update; edges untouched; no node churn.
*Proves: minimal changesets (guards against rebuild-the-node laziness).*

---

## Phase B — Identity regimes (parametrized: run twice)

Every Phase B commit runs under both `PathIdentity` and `FieldIdentity("id")`.
Expected outcomes **differ by design**; the table is the artifact.

**B1** — rename `people/bob.yaml → people/robert.yaml`, same `id: bob` inside.
- FieldIdentity: **graph unchanged.** Rename is cosmetic.
- PathIdentity: delete + create; inbound edges dangle (declared → re-deferred
  per policy; this is the regime's documented sharp edge).

**B2** — edit `people/alice.yaml` in place: `id: alice → alicia`. Path stable.
- FieldIdentity: old node deleted, new node created; edges keyed to `alice`
  dangle. *The "typo fix destroys history" sharp edge — assert loud warning in
  compile output.*
- PathIdentity: plain property update; nothing else moves.

**B3 (compile-error test, not a commit that lands)** — add a file matching
both `people.py` (proposes `FieldIdentity("id")`) and a deliberately
conflicting test manifest proposing `FieldIdentity("email")`, where the two
fields differ.
→ **compile fails**, error names the file and both strategies.
*Proves: unanimity rule; ambiguity is loud, never a coin flip.*
(Variant: both propose `FieldIdentity("id")` — agreement, compiles clean.)

---

## Phase C — Auto-hydrated edges (convention layer)

**C1** — add `people/carol.yaml` containing `mentor: people/alice.yaml`
(no declared rule for `mentor`). Target exists.
→ auto-edge `(:carol)-[:MENTOR]->(:alice)`; type name from fixed
canonicalization (uppercase-snake of key). *Proves: existence-gated
hydration; deterministic naming.*

**C2** — add `people/dave.yaml` containing `buddy: people/erin.yaml`.
No such file exists.
→ **no edge, no pending obligation**; string retained as inert property.
*Proves: the compiler doesn't gamble on guesses.*

**C3** — add `people/erin.yaml`.
→ dave's `MENTOR`-style auto-edge **now materializes**, though dave's file is
not in the diff.
*Proves: reverse index of unresolved path-candidates; the second
commutation-forcer. This is the test that makes existence-gating honest.*

**C4** — modify carol: `mentor` value changes to `people/robert.yaml`.
→ old auto-edge deleted, new one created. *Proves: reference update as edge
churn, convention layer.*

---

## Phase D — Labels are derived, not sticky

**D1** — add `people/frank.yaml` with both `email` and `employee_no`.
→ one node, labels `:Person:Employee` **stacked**. Identity proposals from
both manifests agree (both `FieldIdentity("id")`) → clean compile.
*Proves: predicates stack; unanimity handles the common concord case
silently.*

**D2** — modify frank: remove `employee_no`.
→ label `:Employee` removed from the existing node; node identity, properties,
edges otherwise untouched.
*Proves: predicates are re-evaluated per commit — labels flip with content;
they are adjectives, not tattoos.*

---

## Phase E — Deletes and policy

**E1** — delete `teams/analytics.yaml` with `on_delete: cascade`.
→ team node removed; incident `MEMBER_OF` edges removed; member nodes remain.

**E2 (compile-error test)** — same delete under `on_delete: block`.
→ **compile fails** with the list of dependent edges.
*Proves: a failing compile is a feature; policy is enforced at plan time,
not discovered at apply time.*

---

## Phase F — Manifest evolution (full-refresh path)

**F1** — modify `manifests/` only: add a new predicate manifest
`contractors.py` (`has field 'agency'`) . Zero data files change. Two
existing people have `agency` fields.
→ compiler detects manifest-touching diff → **full-refresh mode**: recompute
affected datasets wholesale from the tree, diff resulting in-memory graph
against ledger state, emit only the delta (here: two label additions).
*Proves: schema evolution and data evolution are one commit log; refresh mode
produces minimal Cypher even when triggered wholesale.*

**F2 (stretch, xfail acceptable)** — modify `people.py`: change proposed
identity from `FieldIdentity("id")` to `FieldIdentity("email")`.
→ mass re-identification of a whole dataset. Oracle defines the answer;
incremental full-refresh must match. *Mark `xfail` if unfinished by deadline —
naming this trap is worth nearly as much as passing it.*

---

## Coverage map (claim → test)

| Claim in the memo | Test |
|---|---|
| Edges stitched from data, no edge files | A1 |
| Out-of-order data arrival is safe | A2→A3 |
| Renames don't destroy identity (content-key regime) | B1 |
| Identity is a declared policy with known tradeoffs | B1–B2 (parametrized) |
| Ambiguity fails loud | B3, E2 |
| Zero-config edge richness | C1 |
| The compiler doesn't guess unsafely | C2→C3 |
| Labels need no pre-sorted directories | D1–D2 |
| Schema and data share one history | F1–F2 |
| Everything above | the oracle, run after every commit |

**POC floor if the week collapses:** Phase A alone. Each later phase is
independently demoable; B and C are the reviewer-facing money.

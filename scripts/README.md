# scripts — small hands-on entry points

Two runnable programs for poking at the project's raw materials. Both add
the repo root to their own import path, so they run directly inside the
container.

## `hello_diffdelta.py` — see what the compiler sees

```bash
make hello        # or: python scripts/hello_diffdelta.py
```

Builds the demo repository and prints, for every commit, the raw diff
records git hands the compiler — then, where it differs, the same diff
after rename detection. It's the fastest way to *see* the boundary where
graphstage's work begins: the commit that completes bob's deferred edge
never mentions bob; a rename is a delete plus an add until you ask
otherwise; and four very different stories (a name edit, an identity edit,
an edge repoint, a label change) are all just "one modified file" to git.

Also the designated first debugging target: `make debug
FILE=scripts/hello_diffdelta.py`, or the "Hello DiffDelta" launch
configuration in a Dev Container. Put a breakpoint in its delta loop and
step.

## `check_neo4j.py` — prove the database is reachable

```bash
make check-neo4j
```

Reads your `.env`, applies the inside-Docker host rewrite (`localhost` →
`host.docker.internal`), connects, and runs two read-only queries. Prints a
troubleshooting checklist on failure and exits nonzero; writes nothing,
ever.

# scripts — hands-on entry points

Small executables for poking at the raw material. Both add the repo root to
`sys.path` themselves, so they run directly inside the container.

## `hello_diffdelta.py`

```bash
make hello        # or: python scripts/hello_diffdelta.py
```

Builds the fixture repo and prints every commit's DiffDelta objects — first
the raw diff, then (where it differs) the diff after rename detection. This is
the fastest way to *see* the boundary the compiler starts from: A3 never
mentions bob, B1 is delete+add until `find_similar()`, and A4/B2/C4/D2 are
indistinguishable one-file modifications. Also the designated first debugging
target (`make debug FILE=scripts/hello_diffdelta.py`, or the "Hello DiffDelta"
launch config in a Dev Container).

## `check_neo4j.py`

```bash
make check-neo4j
```

Proves the container can reach your configured Neo4j: reads `.env`, applies
the inside-Docker host rewrite (`localhost` → `host.docker.internal`),
connects, runs two read-only queries, and prints a checklist on failure.
Exits 0 on success — nothing is written.

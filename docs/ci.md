# GitHub Actions

Workflows for a data repository on GitHub. One prints the plan of each pull request, and one brings the database to `main` after each merge.

| File in `.github/workflows/` | Runs on | Does | Holds the password |
|---|---|---|---|
| [`check.yml`](#check-a-pull-request) | A pull request | Prints the plan, and fails when it has errors | No |
| [`load.yml`](#load-after-a-merge) | A push to `main` | Loads and checks in one job | While the manifests run |
| [`apply.yml`](#keep-the-password-away-from-the-manifests) | A push to `main` | Plans in one job and applies in another | In jobs that run no manifest, and in `load.yml` when you start it by hand |

`check.yml` with `load.yml` is enough where the people who write manifests may know the password of the database. `apply.yml` is for a repository where others write them too.

## Set up

1. Protect `main` under Settings → Rules. A change needs a pull request, the check `plan` on a branch that is up to date, and an approval that further commits dismiss. A workflow on `main` can read the password, so read changes under `.github/` as you read those under `manifests/`. If you work alone, leave out the approval, because GitHub lets nobody approve their own pull request.
2. Create the environment `graph` under Settings → Environments, limit it to the branch `main`, and give it the password. A workflow that somebody edits on another branch then gets none.

   ```bash
   gh secret set NEO4J_PASSWORD --env graph
   ```

3. Workflows are YAML files, so leave them out of the graph:

   ```python
   class Graph(GraphRules):
       ignore_paths = (".github/**",)
   ```

4. Copy the workflows, with the address and the user of your database under `env`. Add `NEO4J_DATABASE` there for a database other than the default one of the server.

| Point | Detail |
|---|---|
| Loads by hand | Leave loads to the workflow from here on. A commit that was loaded from a branch and squashed on its merge is not in `main`, and each later run then stops |
| Versions | The jobs that run manifests need the same versions of Python, graphstage, PyYAML and the packages that the manifests import. Add those packages to the `pip install` lines, with their versions. After a change of one, `gse load` can plan from the graph, which also removes what others changed on its nodes. The plan of the pull request does not show that. `gse plan --from-graph HEAD` does, on a computer that reaches the database |
| A private repository with GitHub Free | It has no such rules and environments. Leave out step 1, `--env graph` and the lines `environment: graph`. A workflow on any branch can then read the password |
| A database that GitHub cannot reach | The jobs with `environment: graph` need a self-hosted runner in its network, named in `runs-on`. A workflow on any branch can use that runner as well, and what it leaves there can read the password in a later job. GitHub has [advice for this](https://docs.github.com/en/actions/reference/security/secure-use#hardening-for-self-hosted-runners), such as a new machine for each job, and advises against such runners in a public repository |

## Check a pull request

```yaml
# .github/workflows/check.yml
name: Check

on: pull_request

permissions:
  contents: read

jobs:
  plan:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    defaults:
      run:
        shell: bash
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 2
          persist-credentials: false
      - uses: actions/setup-python@v7
        with:
          python-version: "3.14"
      - run: pip install "graphstage[apply] @ git+https://github.com/mikewheel/graph-staging-experiment.git@v0.4.0" PyYAML==6.0.5
      - run: gse plan HEAD^1 HEAD 2>&1 | tee plan.txt
      - if: always()
        run: |
          (echo '```'; head -c 900000 plan.txt; echo '```') >> "$GITHUB_STEP_SUMMARY"
```

- `HEAD` is the pull request merged into `main`, and `HEAD^1` is `main`, so the plan holds what the merge would change.
- The plan is on the summary page of the run. [Commit and plan](../AGENTS.md#4-commit-and-plan) says what to look at. Read what it deletes before you merge, because the load deletes all of it without asking, up to the whole graph.
- `shell: bash` makes the job fail when `gse plan` fails and `tee` does not.
- When `main` has an error, the pull request that corrects it fails too, because its plan starts from `main`, and that plan lists no changes. Plan the correction on a computer from the last commit without an error, `gse plan <commit> HEAD`, and lift the rule for its merge.

## Load after a merge

```yaml
# .github/workflows/load.yml
name: Load

on:
  push:
    branches: [main]
  workflow_dispatch:
    inputs:
      options:
        description: Options for gse load, such as --allow-rewind

permissions:
  contents: read

concurrency:
  group: graph

env:
  NEO4J_URI: neo4j+s://graph.example.org:7687
  NEO4J_USERNAME: neo4j

jobs:
  load:
    runs-on: ubuntu-latest
    timeout-minutes: 30
    environment: graph
    steps:
      - uses: actions/checkout@v7
        with:
          ref: main
          fetch-depth: 0
          persist-credentials: false
      - uses: actions/setup-python@v7
        with:
          python-version: "3.14"
      - run: pip install "graphstage[apply] @ git+https://github.com/mikewheel/graph-staging-experiment.git@v0.4.0" PyYAML==6.0.5
      - run: |
          gse load HEAD $OPTIONS
          gse check
        env:
          OPTIONS: ${{ inputs.options }}
          NEO4J_PASSWORD: ${{ secrets.NEO4J_PASSWORD }}
```

- The first run fills an empty database.
- `concurrency` lets one load run at a time. The next one waits, and loads the newest commit of `main`. When a third one comes, GitHub cancels the one that waits. Start that one again if you had started it by hand with an option.
- `fetch-depth: 0` fetches the whole history, because the database can be at any commit of it.
- `HEAD` stands before the options, so that nobody can name another branch there, whose manifests would run with the password.

| When a run fails | Do |
|---|---|
| `gse load` ends with status 2 and lists errors | The graph stays at the commit before. Correct the files in a pull request |
| `gse load` ends with status 3 | The graph is at a commit that `main` lacks, as after a rewrite of `main`. When `main` is to replace it, start the workflow from the Actions tab with the option `--allow-rewind` |
| It was cancelled, or lost the database | Run it again. After a load that stopped part of the way, it waits a minute first |
| `gse check` ends with status 1 | Somebody changed the graph by hand. [A graph that differs from its commit](../AGENTS.md#a-graph-that-differs-from-its-commit) has the steps. Take them in a clone of `main`, with the versions of the workflow |

## Keep the password away from the manifests

A manifest is a Python program, and `gse load` runs it in the process that holds the password. Here a job without the password runs the manifests and makes the plan, and another one applies it.

```yaml
# .github/workflows/apply.yml
name: Apply

on:
  push:
    branches: [main]

permissions:
  contents: read

concurrency:
  group: graph

env:
  NEO4J_URI: neo4j+s://graph.example.org:7687
  NEO4J_USERNAME: neo4j
  GRAPHSTAGE: graphstage[apply] @ git+https://github.com/mikewheel/graph-staging-experiment.git@v0.4.0

jobs:
  ledger:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    environment: graph
    outputs:
      commit: ${{ steps.ledger.outputs.commit }}
    steps:
      - uses: actions/setup-python@v7
        with:
          python-version: "3.14"
      - run: pip install "$GRAPHSTAGE"
      - id: ledger
        run: |
          commit=$(gse ledger)
          echo "commit=$commit" >> "$GITHUB_OUTPUT"
        env:
          NEO4J_PASSWORD: ${{ secrets.NEO4J_PASSWORD }}

  plan:
    needs: ledger
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v7
        with:
          ref: main
          fetch-depth: 0
          persist-credentials: false
      - uses: actions/setup-python@v7
        with:
          python-version: "3.14"
      - run: pip install "$GRAPHSTAGE" PyYAML==6.0.5
      - run: |
          git merge-base --is-ancestor "$LEDGER" HEAD || {
            echo "::error::main does not contain $LEDGER, which the graph is at"
            exit 1
          }
          gse plan "$LEDGER" HEAD
        env:
          LEDGER: ${{ needs.ledger.outputs.commit }}
      - uses: actions/upload-artifact@v7
        with:
          name: plan
          path: plan.json

  apply:
    needs: plan
    runs-on: ubuntu-latest
    timeout-minutes: 30
    environment: graph
    steps:
      - uses: actions/setup-python@v7
        with:
          python-version: "3.14"
      - run: pip install "$GRAPHSTAGE"
      - uses: actions/download-artifact@v8
        with:
          name: plan
      - run: gse apply plan.json
        env:
          NEO4J_PASSWORD: ${{ secrets.NEO4J_PASSWORD }}
```

Keep `load.yml` for the cases below, and start it from the Actions tab. It runs the manifests of `main` with the password, so read what changed under `manifests/` before you start it. Make two changes in the file:

- Take out the two lines of `push`.
- Add your login, because GitHub lets everybody with write access start a workflow:

  ```yaml
  jobs:
    load:
      if: github.triggering_actor == 'your-login'
  ```

| Case | Do |
|---|---|
| The first load, also for a graph that was loaded from a computer | Start `load.yml` |
| Another version of Python, PyYAML or a package that a manifest imports | Change it in every file and start `load.yml`. Until then `gse apply` refuses each plan. Another version of graphstage can need the same |
| The job `plan` says that `main` does not contain the commit of the graph | `main` was rewritten, or somebody loaded a commit that it lacks. Start `load.yml` with the option `--allow-rewind` |
| `gse apply` was stopped part of the way, and the job `ledger` of each later run fails with status 3 | Start `load.yml`. Or choose "Re-run failed jobs" in the run that was stopped, which applies the same plan again, and then in the newest one |
| `gse apply` says that the graph is not the one that the plan starts from | Somebody deleted a part of it, and each later run fails too. Start `load.yml`, which also removes what others changed on the nodes of the graph |
| To see whether somebody changed the graph | Start `load.yml`. No job here runs `gse check` |

- The manifests decide what the plan holds, and `gse apply` deletes all that the plan lists. Read both in the pull request.
- A plan runs in any direction, so also back to an older commit, and `gse load` alone asks for `--allow-rewind` there. The job `plan` therefore checks with `git merge-base` that `main` contains the commit of the graph.
- To have a person approve each load, make a second environment with the same password, the same limit to `main` and required reviewers. Name it in the job `apply` and in `load.yml`. GitHub offers required reviewers in public repositories and with Enterprise.

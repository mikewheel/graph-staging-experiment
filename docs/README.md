# docs

The documentation site: a [Sphinx](https://www.sphinx-doc.org) build with the [Furo](https://pradyunsg.me/furo/) theme that reads markdown through [MyST](https://myst-parser.readthedocs.io).

![Sphinx builds the site from the repository's markdown files and the package's docstrings, and GitHub Actions publishes it to GitHub Pages](diagrams/docs-site.svg)

## Build

```bash
just docs          # writes docs/_build/html/index.html
```

Without the dev container:

```bash
pip install -e ".[docs]"
sphinx-build -b html -c docs . docs/_build/html
```

## Where a page comes from

The Sphinx source directory is the repository root and the configuration is `docs/conf.py`. The repository's markdown files are the site's pages, and a relative link between two of them works on GitHub and on the site.

| Page | Source |
|---|---|
| Landing page | `docs/index.md` |
| Tutorial, glossary | `docs/tutorial.md`, `docs/glossary.md` |
| Shared manifest code | `docs/shared-manifest-code.md` |
| GitHub Actions | `docs/ci.md` |
| Overview and setup | `README.md` |
| Agent guide | `AGENTS.md` |
| Reference | `SPEC.md` |
| Folder guides | the `README.md` of `graphstage/`, `tests/`, `tools/`, `scripts/`, `notebooks/` and `docs/` |
| Plans | `plans/*.md` |
| API reference | `docs/api/*.md`, one page per module, which autodoc fills from the docstrings |
| Diagrams | `docs/diagrams/*.svg`, drawn by `tools/make_diagrams.py` |

`include_patterns` in `conf.py` names each markdown file outside `docs/` that joins the site. `docs/_extra/index.html` redirects the site root to `docs/index.html`.

The docstrings are written like the pages: `code` in single backticks, and markdown tables. Two functions in `conf.py` turn them into what autodoc reads, and leave constants out of the API reference.

## Publish

| Host | How |
|---|---|
| GitHub Pages | `.github/workflows/docs.yml` builds and deploys on every push to `main`, and on request from the Actions tab. It needs the repository setting Pages → Source set to "GitHub Actions". |
| Read the Docs | `.readthedocs.yaml` runs the same build once the repository is imported at readthedocs.org. |

## Change

| To | Do |
|---|---|
| Add a markdown page | Add it to a `toctree` in `index.md`. A file outside `docs/` also goes in `include_patterns` in `conf.py`. |
| Add a module to the API reference | Copy a page under `api/`, and name it in a table and in the `toctree` of `api/index.md`. `tests/test_docs_site.py` fails for a module without a page. |
| Change a diagram | Edit its function in `tools/make_diagrams.py`, run `just diagrams`, look at the picture and commit the SVG. |
| Update quoted terminal output | Run the command against the demo repository and paste what it prints. The demo repository has the same commit ids on every machine. |

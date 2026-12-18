# docs — the documentation site

A [Sphinx](https://www.sphinx-doc.org) site, in the Read the Docs style
([Furo](https://pradyunsg.me/furo/) theme, markdown via
[MyST](https://myst-parser.readthedocs.io)), that bundles everything:
the overview, the tutorial, the glossary, the setup guide, the
architecture, the normative specs, the per-folder READMEs, and an API
reference generated from the code's own docstrings.

## The one unusual thing about it

The Sphinx **source directory is the repository root**, with the
configuration here in `docs/` (`sphinx-build -c docs . …`). That means the
repo's markdown files *are* the site's pages: their relative links to each
other become site navigation, and there is no copied prose to drift out of
date. To change the site's content, **edit the markdown where it lives.**
This folder only owns the landing page (`index.md`), the tutorial and
glossary (site-only pages), the API stubs (`api/*.md`), and the theme
configuration (`conf.py`).

## Building locally

```bash
just docs                 # inside the dev workflow -> docs/_build/html/index.html
```

or anywhere with the docs extra installed:

```bash
pip install -e ".[docs]"
sphinx-build -b html -c docs . docs/_build/html
```

## Deploying

- **GitHub Pages** (recommended): `.github/workflows/docs.yml` builds and
  deploys on every push to `main`. One-time setup: repository **Settings →
  Pages → Build and deployment → Source: GitHub Actions**. The site then
  lives at `https://<user>.github.io/<repo>/`. Any branch can be deployed
  by hand from the Actions tab (**docs → Run workflow**).
- **Read the Docs**: `.readthedocs.yaml` at the repo root runs the same
  build via `build.commands`; import the repository at readthedocs.org and
  it just builds.

## Maintaining

- **New markdown document?** Add its path to `include_patterns` in
  `conf.py` and a line to the right `toctree` in `index.md`.
- **New library module?** Add a stub under `api/` (copy any existing one)
  and a line to `api/index.md`.
- **Changed behavior with quoted terminal output?** The tutorial and
  overview quote *real* output, reproducible because the demo repo builds
  with fixed SHAs. If output changes shape, re-run the commands and paste
  reality — never hand-edit a quoted snippet.
- The API pages render whatever the docstrings say; keeping docstrings
  honest in the source keeps the reference honest for free.

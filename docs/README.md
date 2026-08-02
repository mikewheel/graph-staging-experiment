# docs — the Sphinx site

A [Sphinx](https://www.sphinx-doc.org) + [Furo](https://pradyunsg.me/furo/) +
[MyST](https://myst-parser.readthedocs.io) site that bundles every canonical
markdown document in this repository — README, SETUP, ARCHITECTURE, the three
normative specs, the per-module READMEs — plus an API reference generated
from the source docstrings.

## The one unusual thing

The Sphinx **source directory is the repository root**, with `conf.py` here
in `docs/` (`sphinx-build -c docs . …`). That means the repo's own markdown
files ARE the site's pages: their relative links to each other resolve as
site navigation, and there is no copied or duplicated prose to drift. To
change the site's content, edit the markdown where it lives; this directory
only owns the landing page (`index.md`), the API stubs (`api/*.md`), and the
theme configuration.

## Building locally

Inside the dev container (the image includes the docs toolchain):

```bash
make docs                 # -> docs/_build/html/index.html
```

or anywhere with the docs extra installed:

```bash
pip install -e ".[docs]"
sphinx-build -b html -c docs . docs/_build/html
```

## Deploying

- **GitHub Pages** (recommended): `.github/workflows/docs.yml` builds the
  site on every push to `main` and deploys it with the official Pages
  actions. One-time setup: repository **Settings → Pages → Build and
  deployment → Source: GitHub Actions**. The site then lives at
  `https://<user>.github.io/<repo>/`.
- **Read the Docs**: `.readthedocs.yaml` at the repo root uses
  `build.commands` to run the same root-as-srcdir build. Import the repo at
  readthedocs.org and it just builds.

## Maintaining

- New markdown doc? Add its path to `include_patterns` in `conf.py` and a
  line in the right `toctree` of `index.md`.
- New library module? Add a stub under `api/` (copy any existing one) and a
  line to `api/index.md`.
- The API pages render module docstrings and public members via autodoc;
  keeping docstrings honest in the source keeps the site honest for free.

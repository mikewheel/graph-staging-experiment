# graphstage.manifest

```{eval-rst}
.. automodule:: graphstage.manifest
   :no-members:
```

The names come from `graphstage` itself:

```python
from graphstage import EdgeRule, FieldIdentity, GraphRules, NodeManifest
```

## The graph and its kinds of node

```{eval-rst}
.. autoclass:: graphstage.manifest.GraphRules
.. autoclass:: graphstage.manifest.NodeManifest
```

## Relationships

```{eval-rst}
.. autoclass:: graphstage.manifest.EdgeRule
.. autoclass:: graphstage.manifest.ParentEdge
.. autoclass:: graphstage.manifest.Label
.. autofunction:: graphstage.manifest.any_of
.. autofunction:: graphstage.manifest.canon
```

## The key of a node

```{eval-rst}
.. autoclass:: graphstage.manifest.FieldIdentity
.. autoclass:: graphstage.manifest.PathIdentity
```

## The layout of a record

```{eval-rst}
.. autoclass:: graphstage.manifest.File
.. autoclass:: graphstage.manifest.Folder
.. autoclass:: graphstage.manifest.Part
.. autoclass:: graphstage.manifest.Ignored
```

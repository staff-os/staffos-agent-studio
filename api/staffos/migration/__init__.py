"""Resource migration: move apps, agents and skills between environments, with what they depend on.

Layout::

    package.py    the zip format and its manifest
    refs.py       finding and rewriting cross-resource references in configuration documents
    catalog.py    what this workspace can export, and the closure of a selection
    exporter.py   building a package
    matching.py   which resource here a packaged one corresponds to, and the strategies it allows
    planner.py    the analysis shown before an import is confirmed
    importer.py   applying a package
    service.py    task lifecycle, logs and stored packages
    tasks.py      the Celery entry point
    models.py     tasks, task logs and the lineage map

The design and its limits are written up in ``docs/staffos/resource-migration.md``.
"""

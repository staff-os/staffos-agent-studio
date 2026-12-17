"""Data behind the enterprise overview page (`/` in the console).

Upstream's home page is a gallery of example apps. This deployment replaces it with an overview
built around what a console user is actually in the middle of, which needs two things upstream
has no endpoint for: the work waiting on *me* across every app, and what the team changed
recently. Both are cross-app aggregations; every statistics endpoint upstream ships is scoped to
a single app.

The queries live here rather than in the controller because ``scripts/lint_controller_sqlalchemy.py``
forbids new SQLAlchemy in controllers, and because keeping them out of the request layer is what
makes them testable without a Flask app.
"""

from .service import ActivityKind, HomeItem, HomeService, SubjectKind, TodoKind

__all__ = [
    "ActivityKind",
    "HomeItem",
    "HomeService",
    "SubjectKind",
    "TodoKind",
]

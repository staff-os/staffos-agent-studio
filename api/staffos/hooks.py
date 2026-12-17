"""
Hook registry -- the seam through which enterprise behaviour is attached to upstream code.

The point of this module is to keep the *number* of upstream touches bounded. Without it, every
new customisation means another edit inside an upstream function body, and every such edit is a
future merge conflict. With it, one upstream line

    hooks.emit("account.created", account=account)

buys an unlimited number of enterprise behaviours, all of them living in this package.

Two kinds of hooks, deliberately distinguished:

``emit`` / ``on``
    Notifications. Handlers cannot influence the caller. An exception in a handler is logged and
    swallowed, because an enterprise side effect must never take down an upstream request path.

``apply`` / ``filter_``
    Transformations. Handlers are chained, each receiving the previous handler's return value.
    Exceptions here propagate: a filter that silently fails to apply would change behaviour
    invisibly, which is worse than a loud failure.

Registration is expected to happen exactly once, during ``ext_staffos.init_app``, before the
first request is served. The registry is therefore not guarded by a lock; registering handlers
at request time is not supported.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

_listeners: dict[str, list[Callable[..., Any]]] = defaultdict(list)
_filters: dict[str, list[Callable[..., Any]]] = defaultdict(list)


def on(name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a notification handler for ``name``. Usable as a decorator."""

    def decorator(handler: Callable[..., Any]) -> Callable[..., Any]:
        _listeners[name].append(handler)
        return handler

    return decorator


def filter_(name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Register a transformation handler for ``name``. Usable as a decorator.

    Handlers run in registration order and must return a value of the same type they receive.
    """

    def decorator(handler: Callable[..., Any]) -> Callable[..., Any]:
        _filters[name].append(handler)
        return handler

    return decorator


def emit(name: str, /, **kwargs: Any) -> None:
    """Notify all handlers of ``name``. Never raises."""
    for handler in _listeners.get(name, ()):
        try:
            handler(**kwargs)
        except Exception:
            logger.exception("staffos hook %s failed in %s", name, getattr(handler, "__qualname__", handler))


def apply[T](name: str, value: T, /, **kwargs: Any) -> T:
    """Pass ``value`` through every filter registered for ``name`` and return the result.

    Returns ``value`` unchanged when nothing is registered, which is what makes it safe to place
    an ``apply`` call in an upstream code path before any enterprise filter exists.
    """
    for handler in _filters.get(name, ()):
        value = handler(value, **kwargs)
    return value


def registered() -> dict[str, list[str]]:
    """Introspection for the verify script and for logging at startup."""
    return {
        "listeners": sorted(f"{name} -> {len(handlers)}" for name, handlers in _listeners.items() if handlers),
        "filters": sorted(f"{name} -> {len(handlers)}" for name, handlers in _filters.items() if handlers),
    }


def reset() -> None:
    """Drop every registration. For tests only."""
    _listeners.clear()
    _filters.clear()

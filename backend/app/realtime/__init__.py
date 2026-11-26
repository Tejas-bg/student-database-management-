"""Secure realtime foundation for the GM University Management System.

MySQL remains the source of truth. Events are stored in ``event_outbox`` inside
the same transaction as the business write and are emitted only after commit.
"""

from __future__ import annotations

from flask_socketio import SocketIO

socketio = SocketIO(
    async_mode="threading",
    path="/socket.io",
    cors_allowed_origins=[],
    logger=False,
    engineio_logger=False,
)


def init_app(app):
    """Attach Socket.IO to the existing Flask application factory."""
    app.config.setdefault("REALTIME_NAMESPACE", "/realtime")
    app.config.setdefault("REALTIME_POLL_MS", 15000)
    app.config.setdefault("REALTIME_PAGE_SIZE", 100)

    socketio.init_app(
        app,
        async_mode=app.config.get("SOCKETIO_ASYNC_MODE", "threading"),
        path=app.config.get("SOCKETIO_PATH", "/socket.io"),
        cors_allowed_origins=app.config.get("SOCKETIO_CORS_ORIGINS", []),
        logger=bool(app.config.get("SOCKETIO_LOGGER", False)),
        engineio_logger=bool(app.config.get("ENGINEIO_LOGGER", False)),
    )

    from . import socketio_handlers

    socketio_handlers.register_handlers(app)
    app.extensions["gmu_socketio"] = socketio
    return socketio


__all__ = ["socketio", "init_app"]

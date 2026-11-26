"""WSGI entry point.

Run locally with:
    .\\.venv\\Scripts\\python.exe wsgi.py
"""

from __future__ import annotations

import os

from app import create_app
from app.realtime import socketio

app = create_app()


if __name__ == "__main__":
    # socketio.run keeps normal Flask HTTP routes and adds WebSocket support.
    socketio.run(
        app,
        host=os.environ.get("FLASK_RUN_HOST", "127.0.0.1"),
        port=int(os.environ.get("FLASK_RUN_PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG", "0") == "1",
        allow_unsafe_werkzeug=True,
    )

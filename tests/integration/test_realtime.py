"""Socket.IO and HTTP fallback tests that do not write to MySQL."""

from __future__ import annotations

from app.realtime import socketio
from app.realtime.events import NAMESPACE


def _received_names(client):
    return [packet["name"] for packet in client.get_received(NAMESPACE)]


def test_authenticated_socket_connect_joins_default_rooms(app, monkeypatch):
    monkeypatch.setattr("app.realtime.socketio_handlers.latest_event_id", lambda: 0)
    monkeypatch.setattr(
        "app.realtime.socketio_handlers.session_user",
        lambda: {"user_id": 11, "role": "student", "student_id": 4, "faculty_id": None},
    )
    client = socketio.test_client(app, namespace=NAMESPACE)
    packets = client.get_received(NAMESPACE)
    names = [packet["name"] for packet in packets]
    assert "realtime:connected" in names
    connected = next(p for p in packets if p["name"] == "realtime:connected")
    assert set(connected["args"][0]["rooms"]) == {"role:student", "user:11", "student:4"}
    client.disconnect(namespace=NAMESPACE)


def test_unauthenticated_socket_connect_is_rejected(app, monkeypatch):
    monkeypatch.setattr("app.realtime.socketio_handlers.latest_event_id", lambda: 0)
    monkeypatch.setattr("app.realtime.socketio_handlers.session_user", lambda: None)
    client = socketio.test_client(app, namespace=NAMESPACE)
    assert client.is_connected(NAMESPACE) is False


def test_socket_subscription_authorization(app, monkeypatch):
    monkeypatch.setattr("app.realtime.socketio_handlers.latest_event_id", lambda: 0)
    monkeypatch.setattr(
        "app.realtime.socketio_handlers.session_user",
        lambda: {"user_id": 11, "role": "student", "student_id": 4, "faculty_id": None},
    )
    client = socketio.test_client(app, namespace=NAMESPACE)
    client.get_received(NAMESPACE)
    client.emit(
        "subscribe",
        {
            "rooms": [
                "student:4",
                "user:11",
                "student:5",
                "user:12",
                "role:admin",
            ]
        },
        namespace=NAMESPACE,
    )
    packets = client.get_received(NAMESPACE)
    subscribed = next(p for p in packets if p["name"] == "realtime:subscribed")
    data = subscribed["args"][0]
    assert set(data["rooms"]) == {"student:4", "user:11"}
    assert set(data["denied"]) == {"student:5", "user:12", "role:admin"}
    client.disconnect(namespace=NAMESPACE)


def test_http_fallback_returns_only_authorized_events(app, client, monkeypatch):
    with client.session_transaction() as session:
        session["user_id"] = 11
        session["role"] = "student"
        session["student_id"] = 4

    monkeypatch.setattr(
        "app.routes.realtime.fetch_events_after",
        lambda after, user, limit: [
            {
                "event_id": 9,
                "event_type": "attendance.marked",
                "room": "student:4",
                "payload": {"session_id": 2, "status": "present"},
            }
        ],
    )
    monkeypatch.setattr("app.routes.realtime.latest_event_id", lambda: 9)
    deliveries = []
    monkeypatch.setattr(
        "app.routes.realtime.record_delivery",
        lambda event_id, user_id: deliveries.append((event_id, user_id)),
    )

    response = client.get("/api/realtime/events?after=3&limit=50")
    assert response.status_code == 200
    body = response.get_json()
    assert body["latest_event_id"] == 9
    assert body["events"][0]["event_id"] == 9
    assert "usn" not in body["events"][0]["payload"]
    assert deliveries == [(9, 11)]


def test_realtime_status_requires_login(client):
    response = client.get("/api/realtime/status")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_frontend_api_paths_are_valid(app, client):
    with client.session_transaction() as session:
        session["user_id"] = 11
        session["role"] = "student"
        session["student_id"] = 4
        session["display_name"] = "Test Student"

    me_response = client.get("/me")
    assert me_response.status_code == 200
    assert me_response.get_json()["user_id"] == 11

    csrf_response = client.get("/csrf-token")
    assert csrf_response.status_code == 200
    assert csrf_response.get_json()["csrf_token"]

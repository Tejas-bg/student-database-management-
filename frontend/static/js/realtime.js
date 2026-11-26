/* ==========================================================================
   GM University Management System — realtime client

   Responsibilities:
   - Connect to the authenticated Socket.IO namespace.
   - Show a live connection status indicator.
   - Deduplicate events by event_id.
   - Recover missed events through Socket.IO catch-up and an HTTP fallback.
   - Expose events to page modules through CustomEvent; never write UI data
     from an event alone. Modules must refetch from the MySQL-backed API.
   ========================================================================== */

(function () {
  "use strict";

  var config = window.GMU_REALTIME_CONFIG || {};
  var body = document.body;
  var listeners = [];
  var seenEventIds = Object.create(null);
  var lastEventId = 0;
  var socket = null;
  var pollTimer = null;
  var started = false;
  var statusBadge = null;
  var pendingRooms = [];

  var NAMESPACE = config.namespace || "/realtime";
  var SOCKET_PATH = config.socketPath || "/socket.io";
  var EVENTS_URL = config.eventsUrl || "/api/realtime/events";
  var STATUS_URL = config.statusUrl || "/api/realtime/status";
  var POLL_MS = Math.max(5000, parseInt(config.pollMs, 10) || 15000);
  var PAGE_SIZE = Math.max(1, Math.min(200, parseInt(config.pageSize, 10) || 100));

  function storageKey() {
    return "gmu:realtime:last-event:" + (config.userId || "anonymous");
  }

  function readStoredCursor() {
    try {
      return parseInt(window.localStorage.getItem(storageKey()), 10) || 0;
    } catch (error) {
      return 0;
    }
  }

  function storeCursor(value) {
    try {
      window.localStorage.setItem(storageKey(), String(value));
    } catch (error) {
      /* Storage can be unavailable; deduplication still works in memory. */
    }
  }

  function ensureBadge() {
    if (statusBadge) {
      return statusBadge;
    }
    statusBadge = document.querySelector("[data-realtime-status]");
    if (!statusBadge) {
      statusBadge = document.createElement("div");
      statusBadge.className = "nx-realtime-status";
      statusBadge.setAttribute("data-realtime-status", "connecting");
      statusBadge.setAttribute("role", "status");
      statusBadge.setAttribute("aria-live", "polite");
      document.body.appendChild(statusBadge);
    }
    return statusBadge;
  }

  function setStatus(state, label) {
    var badge = ensureBadge();
    badge.className = "nx-realtime-status nx-realtime-status--" + state;
    badge.setAttribute("data-realtime-status", state);
    badge.textContent = label;
    badge.setAttribute("title", "Live update connection: " + label);
  }

  function dispatch(event) {
    listeners.slice().forEach(function (handler) {
      try {
        handler(event);
      } catch (error) {
        /* A page handler must never break the shared realtime client. */
      }
    });
    try {
      window.dispatchEvent(new CustomEvent("gmu-realtime-event", { detail: event }));
      if (event.event_type) {
        window.dispatchEvent(new CustomEvent("gmu-realtime:" + event.event_type, { detail: event }));
      }
    } catch (error) {
      /* CustomEvent is unavailable in very old browsers; listeners still ran. */
    }
  }

  function acceptEvent(event) {
    if (!event || typeof event !== "object") {
      return false;
    }
    var id = event.event_id;
    if (id === undefined || id === null) {
      return false;
    }
    var key = String(id);
    if (seenEventIds[key]) {
      return false;
    }
    seenEventIds[key] = true;
    var numericId = parseInt(id, 10);
    if (numericId > lastEventId) {
      lastEventId = numericId;
      storeCursor(lastEventId);
    }
    dispatch(event);
    return true;
  }

  function acceptBatch(events) {
    var count = 0;
    (events || []).forEach(function (event) {
      if (acceptEvent(event)) {
        count += 1;
      }
    });
    return count;
  }

  function configuredRooms() {
    var rooms = pendingRooms.slice();
    var fromBody = body.getAttribute("data-realtime-rooms");
    if (fromBody) {
      fromBody.split(",").forEach(function (room) {
        room = room.trim();
        if (room && rooms.indexOf(room) === -1) {
          rooms.push(room);
        }
      });
    }
    return rooms;
  }

  function subscribeRooms(rooms) {
    (rooms || []).forEach(function (room) {
      if (pendingRooms.indexOf(room) === -1) {
        pendingRooms.push(room);
      }
    });
    if (socket && socket.connected) {
      var list = configuredRooms();
      if (list.length) {
        socket.emit("subscribe", { rooms: list });
      }
    }
  }

  function catchupHttp() {
    return fetch(EVENTS_URL + "?after=" + encodeURIComponent(String(lastEventId)) + "&limit=" + PAGE_SIZE, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    })
      .then(function (response) {
        return response.ok ? response.json() : null;
      })
      .then(function (payload) {
        if (payload && Array.isArray(payload.events)) {
          acceptBatch(payload.events);
        }
        return payload;
      })
      .catch(function () {
        if (!socket || !socket.connected) {
          setStatus("offline", "Updates paused — retrying");
        }
        return null;
      });
  }

  function catchup() {
    if (socket && socket.connected) {
      socket.emit("catchup", { after: lastEventId, limit: PAGE_SIZE });
    } else {
      catchupHttp();
    }
  }

  function startPolling() {
    if (pollTimer) {
      return;
    }
    pollTimer = window.setInterval(catchupHttp, POLL_MS);
  }

  function stopPolling() {
    if (pollTimer) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function startSocket() {
    if (typeof window.io !== "function") {
      setStatus("offline", "Live updates unavailable");
      startPolling();
      return;
    }

    socket = window.io(NAMESPACE, {
      path: SOCKET_PATH,
      transports: ["websocket", "polling"],
      withCredentials: true,
      reconnection: true,
      reconnectionAttempts: Infinity,
      reconnectionDelay: 1000,
      reconnectionDelayMax: 10000,
      timeout: 8000,
    });

    socket.on("connect", function () {
      setStatus("live", "Live");
      stopPolling();
      var rooms = configuredRooms();
      if (rooms.length) {
        socket.emit("subscribe", { rooms: rooms });
      }
      catchup();
    });

    socket.on("disconnect", function () {
      setStatus("reconnecting", "Reconnecting…");
      startPolling();
    });

    socket.on("connect_error", function () {
      setStatus("reconnecting", "Reconnecting…");
      startPolling();
    });

    socket.on("realtime:connected", function () {
      /* Do not advance the cursor here: catch-up must still replay missed IDs. */
      catchup();
    });

    socket.on("realtime:event", function (event) {
      acceptEvent(event);
    });

    socket.on("realtime:catchup", function (payload) {
      if (payload && payload.events) {
        acceptBatch(payload.events);
      }
    });

    socket.on("realtime:denied", function () {
      setStatus("limited", "Limited live access");
    });
  }

  function initIdentity(callback) {
    var fromConfig = config.userId || body.getAttribute("data-realtime-user-id");
    if (fromConfig) {
      config.userId = fromConfig;
      callback(String(fromConfig));
      return;
    }
    fetch("/me", { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (response) {
        return response.ok ? response.json() : null;
      })
      .then(function (payload) {
        if (payload && payload.authenticated) {
          config.userId = String(payload.user_id);
          if (!config.role) {
            config.role = payload.role;
          }
          callback(config.userId);
        } else {
          setStatus("offline", "Sign in for live updates");
        }
      })
      .catch(function () {
        setStatus("offline", "Live status unavailable");
      });
  }

  function start() {
    if (started) {
      return;
    }
    started = true;
    ensureBadge();
    setStatus("connecting", "Connecting…");
    initIdentity(function () {
      lastEventId = readStoredCursor();
      startSocket();
      catchupHttp();
    });

    document.addEventListener("visibilitychange", function () {
      if (!document.hidden) {
        catchup();
      }
    });
  }

  window.GMURealtime = {
    start: start,
    on: function (handler) {
      if (typeof handler === "function") {
        listeners.push(handler);
      }
      return function () {
        var index = listeners.indexOf(handler);
        if (index !== -1) {
          listeners.splice(index, 1);
        }
      };
    },
    subscribe: subscribeRooms,
    refresh: catchup,
    lastEventId: function () {
      return lastEventId;
    },
    status: function () {
      return statusBadge ? statusBadge.getAttribute("data-realtime-status") : "idle";
    },
    config: config,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();

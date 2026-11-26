/* ==========================================================================
   GM University Management System — notification centre (Phase 9)

   All notification content is fetched from the authenticated MySQL-backed API.
   Socket.IO events are used only as a signal to refetch; no private value is
   ever rendered from a broadcast payload.
   ========================================================================== */

(function () {
  "use strict";

  var body = document.body;
  var apiBase = "/api/notifications";
  var role = body.getAttribute("data-notification-role") || body.getAttribute("data-role") || "student";
  var moduleBase = body.getAttribute("data-notification-module-base") || "";
  var csrf = null;
  var items = [];
  var refreshTimer = null;

  var MODULE_BY_CATEGORY = {
    general: "index.html",
    academic: "courses.html",
    exam: "results.html",
    attendance: "attendance.html",
    fees: "fees.html",
    system: "index.html"
  };
  var LABEL_BY_CATEGORY = {
    general: "General", academic: "Academic", exam: "Examination",
    attendance: "Attendance", fees: "Fees", system: "System"
  };

  function ready(fn) {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", fn);
    } else {
      fn();
    }
  }

  function message(text, tone) {
    document.querySelectorAll("[data-notification-message]").forEach(function (node) {
      node.textContent = text || "";
      node.setAttribute("data-tone", tone || "info");
    });
  }

  function token() {
    if (csrf) {
      return Promise.resolve(csrf);
    }
    return fetch("/csrf-token", { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (response) { return response.ok ? response.json() : null; })
      .then(function (payload) {
        csrf = payload && payload.csrf_token;
        return csrf;
      });
  }

  function api(path, options) {
    options = options || {};
    return fetch(apiBase + path, {
      method: options.method || "GET",
      credentials: "same-origin",
      headers: Object.assign({ Accept: "application/json" }, options.headers || {}),
      body: options.body ? JSON.stringify(options.body) : undefined
    }).then(function (response) {
      return response.json().catch(function () { return null; }).then(function (payload) {
        if (!response.ok) {
          var error = new Error((payload && (payload.description || payload.message)) || "Request failed");
          error.status = response.status;
          throw error;
        }
        return payload;
      });
    });
  }

  function write(path, body, method) {
    return token().then(function (value) {
      return api(path, {
        method: method || "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": value || ""
        },
        body: body
      });
    });
  }

  function formatTime(value) {
    if (!value) { return "—"; }
    var parsed = new Date(String(value).replace(" ", "T") + "Z");
    return isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString();
  }

  function moduleHref(category) {
    var page = MODULE_BY_CATEGORY[category] || "index.html";
    return moduleBase ? (moduleBase.replace(/\/$/, "") + "/" + page) : page;
  }

  function buildItem(item) {
    var wrapper = document.createElement("article");
    wrapper.className = "nx-nt-item";
    wrapper.setAttribute("data-status", item.status === "read" ? "read" : "delivered");
    wrapper.setAttribute("data-notification-id", String(item.notification_id));
    wrapper.setAttribute("role", "listitem");

    var top = document.createElement("div");
    top.className = "nx-nt-item__top";
    var title = document.createElement("div");
    title.className = "nx-nt-item__title";
    if (item.status !== "read") {
      var dot = document.createElement("span");
      dot.className = "nx-nt-item__dot";
      dot.setAttribute("aria-hidden", "true");
      title.appendChild(dot);
    }
    var strong = document.createElement("span");
    strong.textContent = item.title || "Notification";
    title.appendChild(strong);
    var time = document.createElement("span");
    time.className = "nx-nt-item__time";
    time.textContent = formatTime(item.published_at);
    top.appendChild(title);
    top.appendChild(time);
    wrapper.appendChild(top);

    var text = document.createElement("p");
    text.className = "nx-nt-item__message";
    text.textContent = item.message || "";
    wrapper.appendChild(text);

    var meta = document.createElement("div");
    meta.className = "nx-nt-item__meta";
    var category = document.createElement("span");
    category.className = "nx-nt-badge";
    category.textContent = LABEL_BY_CATEGORY[item.category] || item.category || "General";
    meta.appendChild(category);
    var status = document.createElement("span");
    status.className = "nx-nt-badge";
    status.textContent = item.status === "read" ? "Read" : "Unread";
    meta.appendChild(status);
    if (item.archived) {
      var archived = document.createElement("span");
      archived.className = "nx-nt-badge";
      archived.textContent = "Archived";
      meta.appendChild(archived);
    }
    wrapper.appendChild(meta);

    var detail = document.createElement("div");
    detail.className = "nx-nt-detail";
    detail.hidden = true;
    detail.textContent =
      "Delivered " + formatTime(item.delivered_at) +
      (item.read_at ? " · Read " + formatTime(item.read_at) : "") +
      (item.archive_reason ? " · Archive reason: " + item.archive_reason : "");
    wrapper.appendChild(detail);

    var actions = document.createElement("div");
    actions.className = "nx-nt-actions";
    actions.style.marginTop = "10px";

    var toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "nx-btn nx-btn--ghost nx-btn--sm";
    toggle.textContent = "Details";
    toggle.addEventListener("click", function (event) {
      event.stopPropagation();
      detail.hidden = !detail.hidden;
      toggle.textContent = detail.hidden ? "Details" : "Hide details";
    });
    actions.appendChild(toggle);

    if (item.status !== "read") {
      var read = document.createElement("button");
      read.type = "button";
      read.className = "nx-btn nx-btn--secondary nx-btn--sm";
      read.textContent = "Mark read";
      read.addEventListener("click", function (event) {
        event.stopPropagation();
        write("/" + item.notification_id + "/read", {}).then(function () {
          return refresh();
        }).catch(function (error) {
          message(error.message, "error");
        });
      });
      actions.appendChild(read);
    }

    var go = document.createElement("a");
    go.className = "nx-btn nx-btn--primary nx-btn--sm";
    go.href = moduleHref(item.category);
    go.textContent = "Open module";
    actions.appendChild(go);
    wrapper.appendChild(actions);
    return wrapper;
  }

  function render(itemsToRender) {
    items = itemsToRender || [];
    var lists = document.querySelectorAll("[data-notification-list]");
    if (!lists.length) {
      return;
    }
    lists.forEach(function (list) {
      list.textContent = "";
      if (!items.length) {
        var empty = document.createElement("div");
        empty.className = "nx-nt-empty";
        empty.textContent = "No notifications match the current filters.";
        list.appendChild(empty);
        return;
      }
      items.forEach(function (item) { list.appendChild(buildItem(item)); });
    });
    var summary = document.querySelector("[data-notification-summary]");
    if (summary) {
      summary.textContent = items.length + " notification" + (items.length === 1 ? "" : "s") + " shown";
    }
  }

  function updateUnread(count) {
    document.querySelectorAll("[data-unread-count]").forEach(function (node) {
      node.textContent = String(count);
      var button = node.closest("button");
      if (button) {
        button.setAttribute("aria-label", "Notifications, " + count + " unread");
      }
    });
  }

  function filters() {
    var query = [];
    document.querySelectorAll("[data-notification-filter]").forEach(function (node) {
      if (node.value) {
        query.push(encodeURIComponent(node.getAttribute("data-notification-filter")) + "=" + encodeURIComponent(node.value));
      }
    });
    return query.length ? "?" + query.join("&") : "";
  }

  function loadInbox() {
    return api("/inbox" + filters()).then(function (payload) {
      render(payload && payload.notifications ? payload.notifications : []);
      return payload;
    }).catch(function (error) {
      message("Unable to load notifications: " + error.message, "error");
    });
  }

  function loadUnread() {
    return api("/unread-count").then(function (payload) {
      updateUnread(payload && payload.unread ? payload.unread : 0);
    }).catch(function () { /* keep the last known count */ });
  }

  function refresh() {
    if (refreshTimer) {
      window.clearTimeout(refreshTimer);
    }
    refreshTimer = window.setTimeout(function () {
      loadInbox();
      loadUnread();
      loadAnnouncements();
    }, 120);
  }

  function loadAnnouncements() {
    if (role === "student") {
      return Promise.resolve(null);
    }
    return api("/announcements").then(function (payload) {
      var list = document.querySelector("[data-announcement-list]");
      if (!list) {
        return payload;
      }
      var rows = payload.announcements || [];
      list.textContent = "";
      if (!rows.length) {
        list.textContent = "No announcements have been created yet.";
        return payload;
      }
      rows.forEach(function (row) {
        var line = document.createElement("div");
        line.className = "nx-nt-item";
        line.setAttribute("data-notification-id", String(row.notification_id));
        line.textContent = row.title + " · " + row.category + " · " +
          row.recipient_count + " recipients · " + row.read_count + " read" +
          (row.archived ? " · archived" : "");
        var statsButton = document.createElement("button");
        statsButton.type = "button";
        statsButton.className = "nx-btn nx-btn--ghost nx-btn--sm";
        statsButton.textContent = "Statistics";
        statsButton.addEventListener("click", function () { loadStats(row.notification_id); });
        line.appendChild(statsButton);

        var form = document.querySelector("[data-notification-form]");
        if (form && !row.archived) {
          var editButton = document.createElement("button");
          editButton.type = "button";
          editButton.className = "nx-btn nx-btn--secondary nx-btn--sm";
          editButton.textContent = "Edit";
          editButton.addEventListener("click", function () {
            form.setAttribute("data-edit-id", String(row.notification_id));
            form.querySelector('[name="title"]').value = row.title || "";
            form.querySelector('[name="message"]').value = row.message || "";
            form.querySelector('[name="category"]').value = row.category || "general";
            form.querySelector('[name="priority"]').value = row.priority || "normal";
            form.querySelector('[name="expires_at"]').value = row.expires_at || "";
            message("Editing announcement " + row.notification_id + ". Submit to save.");
          });
          line.appendChild(editButton);

          var archiveButton = document.createElement("button");
          archiveButton.type = "button";
          archiveButton.className = "nx-btn nx-btn--ghost nx-btn--sm";
          archiveButton.textContent = "Archive";
          archiveButton.addEventListener("click", function () {
            write("/announcements/" + row.notification_id + "/archive", { reason: "" })
              .then(function () {
                message("Announcement archived.", "success");
                refresh();
              })
              .catch(function (error) { message(error.message, "error"); });
          });
          line.appendChild(archiveButton);
        }
        list.appendChild(line);
      });
      return payload;
    }).catch(function () { return null; });
  }

  function loadStats(id) {
    return api("/stats/" + encodeURIComponent(String(id))).then(function (payload) {
      var target = document.querySelector("[data-notification-stats]");
      if (!target) {
        return;
      }
      target.textContent = "";
      [["Targeted", payload.targeted], ["Delivered", payload.delivered],
       ["Unread", payload.unread], ["Read", payload.read],
       ["Read %", payload.read_percent + "%"]].forEach(function (pair) {
        var cell = document.createElement("div");
        cell.className = "nx-nt-stat";
        var label = document.createElement("span");
        label.className = "nx-label";
        label.textContent = pair[0];
        var value = document.createElement("strong");
        value.textContent = String(pair[1]);
        cell.appendChild(label);
        cell.appendChild(value);
        target.appendChild(cell);
      });
    }).catch(function (error) {
      message("Unable to load statistics: " + error.message, "error");
    });
  }

  function option(value, label) {
    var node = document.createElement("option");
    node.value = value;
    node.textContent = label;
    return node;
  }

  function loadOptions() {
    var targetSelect = document.querySelector("[data-notification-target]");
    if (!targetSelect || role === "student") {
      return Promise.resolve(null);
    }
    return api("/options").then(function (payload) {
      targetSelect.textContent = "";
      if (role === "faculty") {
        (payload.assignments || []).forEach(function (assignment) {
          var value = JSON.stringify({
            target_type: "subject",
            subject_id: assignment.subject_id,
            semester_id: assignment.semester_id,
            section: assignment.section
          });
          targetSelect.appendChild(option(value,
            assignment.course_code + " · Sem " + assignment.semester_number + " · " +
            assignment.subject_code + " · Section " + assignment.section));
        });
      } else {
        targetSelect.appendChild(option(JSON.stringify({ target_type: "all_students" }), "All active students"));
        (payload.departments || []).forEach(function (row) {
          targetSelect.appendChild(option(JSON.stringify({
            target_type: "department", department_id: row.department_id
          }), "Department: " + row.department_name));
        });
        (payload.semesters || []).forEach(function (row) {
          targetSelect.appendChild(option(JSON.stringify({
            target_type: "semester", semester_id: row.semester_id
          }), "Semester: " + row.course_code + " " + row.semester_number + " (" + row.term_label + ")"));
        });
        (payload.sections || []).forEach(function (row) {
          var section = String(row.section || "");
          if (!row.semester_id || !section) {
            return;
          }
          targetSelect.appendChild(option(JSON.stringify({
            target_type: "section", semester_id: row.semester_id, section: section
          }), "Section: " + (row.course_code || "") + " Sem " +
             (row.semester_number || "") + " · " + section));
        });
        (payload.roles || []).forEach(function (row) {
          if (row.role_code !== "admin") {
            targetSelect.appendChild(option(JSON.stringify({
              target_type: "role", target_role: row.role_code
            }), "Role: " + row.role_name));
          }
        });
      }
      return payload;
    }).catch(function (error) {
      message("Unable to load audience options: " + error.message, "error");
    });
  }

  function initComposer() {
    var form = document.querySelector("[data-notification-form]");
    if (!form || role === "student") {
      return;
    }
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      var targetSelect = form.querySelector("[data-notification-target]");
      var targets = [];
      try {
        targets = [JSON.parse(targetSelect.value)];
      } catch (error) {
        message("Select a valid audience.", "error");
        return;
      }
      var payload = {
        title: form.querySelector('[name="title"]').value,
        message: form.querySelector('[name="message"]').value,
        category: form.querySelector('[name="category"]').value,
        priority: form.querySelector('[name="priority"]').value,
        expires_at: form.querySelector('[name="expires_at"]').value,
        targets: targets
      };
      var editId = form.getAttribute("data-edit-id");
      var request = editId
        ? write("/announcements/" + editId, payload, "PUT")
        : write("/announcements", payload, "POST");
      request.then(function () {
        form.reset();
        form.removeAttribute("data-edit-id");
        message(editId ? "Announcement updated and stored." : "Announcement created and stored.", "success");
        refresh();
      }).catch(function (error) {
        message(error.message, "error");
      });
    });
  }

  function initFilters() {
    document.querySelectorAll("[data-notification-filter]").forEach(function (node) {
      node.addEventListener("change", loadInbox);
    });
    var allRead = document.querySelector("[data-notification-mark-all]");
    if (allRead) {
      allRead.addEventListener("click", function () {
        var pending = items.filter(function (item) { return item.status !== "read"; });
        if (!pending.length) {
          message("All displayed notifications are already read.");
          return;
        }
        Promise.all(pending.map(function (item) {
          return write("/" + item.notification_id + "/read", {});
        })).then(function () {
          message("Displayed notifications marked read.", "success");
          refresh();
        }).catch(function (error) {
          message(error.message, "error");
        });
      });
    }
  }

  function initTriggers() {
    document.querySelectorAll("[data-notification-trigger]").forEach(function (form) {
      form.addEventListener("submit", function (event) {
        event.preventDefault();
        var kind = form.getAttribute("data-notification-trigger");
        var input = form.querySelector("input");
        var field = input ? input.name : null;
        var value = input ? parseInt(input.value, 10) : null;
        if (!field || !value || value < 1) {
          message("Enter a valid record ID.", "error");
          return;
        }
        var body = {};
        body[field] = value;
        write("/triggers/" + kind, body)
          .then(function () {
            message("Notification created for the authorized recipients.", "success");
            refresh();
          })
          .catch(function (error) { message(error.message, "error"); });
      });
    });
  }

  function initDropdown() {
    var dropdown = document.querySelector("[data-notification-dropdown]");
    if (!dropdown) {
      return;
    }
    dropdown.textContent = "";
    api("/inbox?limit=5").then(function (payload) {
      (payload.notifications || []).slice(0, 5).forEach(function (item) {
        var line = document.createElement("div");
        line.className = "nx-notification";
        line.textContent = item.title;
        dropdown.appendChild(line);
      });
    }).catch(function () { /* leave the dropdown empty */ });
  }

  function initRealtime() {
    if (!window.GMURealtime || typeof window.GMURealtime.on !== "function") {
      return;
    }
    window.GMURealtime.on(function (event) {
      if (event && typeof event.event_type === "string" && event.event_type.indexOf("notification.") === 0) {
        refresh();
        initDropdown();
      }
    });
  }

  ready(function () {
    initComposer();
    initFilters();
    initTriggers();
    initRealtime();
    loadInbox();
    loadUnread();
    loadAnnouncements();
    loadOptions();
    initDropdown();
  });
})();

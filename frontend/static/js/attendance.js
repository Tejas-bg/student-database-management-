/* ==========================================================================
   GM University Management System — live Attendance workspace wiring.

   Every value shown here comes from a MySQL-backed API. Realtime events only
   trigger a refetch; event payloads are never treated as saved database state.
   Draft sessions can be edited. Finalized sessions are read-only and can only
   be changed through a reason-bearing request that an Administrator reviews.
   ========================================================================== */

(function () {
  "use strict";

  var role = document.body.getAttribute("data-role");
  var page = document.body.getAttribute("data-page");
  if (page !== "attendance") {
    return;
  }

  var host = null;
  var csrfToken = null;

  function toast(title, message, error) {
    if (window.GMU && typeof window.GMU.toast === "function") {
      window.GMU.toast(title, message, error ? { variant: "error" } : undefined);
    }
  }

  function hideStatic(pageRoot) {
    Array.prototype.forEach.call(pageRoot.children, function (node) {
      if (node.classList.contains("nx-breadcrumb") || node.classList.contains("nx-attendance-live")) {
        return;
      }
      node.hidden = true;
    });
  }

  function createHost(title, subtitle) {
    var pageRoot = document.querySelector("main .nx-page") || document.querySelector("main");
    if (!pageRoot) {
      return null;
    }
    hideStatic(pageRoot);
    var section = document.createElement("section");
    section.className = "nx-card nx-attendance-live";
    section.setAttribute("data-attendance-live", "true");
    section.innerHTML =
      '<div class="nx-card__body">' +
      '<h2 class="nx-card__title">' + title + "</h2>" +
      '<p class="nx-card__subtitle">' + subtitle + "</p>" +
      '<div data-attendance-content><p>Loading live university records…</p></div>' +
      "</div>";
    pageRoot.insertBefore(section, pageRoot.firstChild);
    return section.querySelector("[data-attendance-content]");
  }

  function getCsrf() {
    if (csrfToken) {
      return Promise.resolve(csrfToken);
    }
    return fetch("/csrf-token", { credentials: "same-origin" })
      .then(function (response) { return response.json(); })
      .then(function (payload) {
        csrfToken = payload.csrf_token;
        return csrfToken;
      });
  }

  function getJson(url) {
    return fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (response) {
        if (response.ok) {
          return response.json();
        }
        var error = new Error("Request failed");
        error.status = response.status;
        throw error;
      });
  }

  function postJson(url, method, body) {
    return getCsrf().then(function (token) {
      return fetch(url, {
        method: method,
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": token },
        body: JSON.stringify(body),
      }).then(function (response) {
        return response.json().then(function (payload) {
          return { ok: response.ok, payload: payload };
        });
      });
    });
  }

  function option(value, label, selected) {
    var el = document.createElement("option");
    el.value = value == null ? "" : String(value);
    el.textContent = label;
    if (selected) {
      el.selected = true;
    }
    return el;
  }

  function fillSelect(select, rows, labelKey, valueKey, placeholder) {
    if (!select) {
      return;
    }
    var previous = select.value;
    select.innerHTML = "";
    select.appendChild(option("", placeholder));
    rows.forEach(function (row) {
      select.appendChild(option(row[valueKey], row[labelKey]));
    });
    if (previous) {
      select.value = previous;
    }
  }

  function badge(text, kind) {
    var el = document.createElement("span");
    el.className = "nx-badge nx-badge--" + (kind || "info");
    el.textContent = text;
    return el;
  }

  function statusBadge(value) {
    var state = String(value || "draft");
    var kind = state === "finalized" || state === "approved" || state === "present"
      ? "success"
      : (state === "draft" || state === "pending" || state === "absent" ? "warning" : "info");
    return badge(state.charAt(0).toUpperCase() + state.slice(1), kind);
  }

  function workflow(steps) {
    var wrap = document.createElement("div");
    wrap.className = "nx-workflow";
    steps.forEach(function (step, index) {
      var item = document.createElement("span");
      item.className = "nx-workflow__step nx-workflow__step--" + step[1];
      item.textContent = String(index + 1) + ". " + step[0];
      wrap.appendChild(item);
    });
    return wrap;
  }

  function heading(text) {
    var el = document.createElement("h3");
    el.className = "nx-subheading";
    el.textContent = text;
    return el;
  }

  function table(headers, rows) {
    var wrap = document.createElement("div");
    wrap.className = "nx-table-wrap";
    var el = document.createElement("table");
    el.className = "nx-table";
    var thead = document.createElement("thead");
    var headRow = document.createElement("tr");
    headers.forEach(function (text) {
      var th = document.createElement("th");
      th.scope = "col";
      th.textContent = text;
      headRow.appendChild(th);
    });
    thead.appendChild(headRow);
    var tbody = document.createElement("tbody");
    if (!rows.length) {
      var emptyRow = document.createElement("tr");
      var cell = document.createElement("td");
      cell.colSpan = headers.length;
      cell.textContent = "No live records are available for the selected filters.";
      emptyRow.appendChild(cell);
      tbody.appendChild(emptyRow);
    }
    rows.forEach(function (row) {
      var tr = document.createElement("tr");
      row.forEach(function (value) {
        var td = document.createElement("td");
        if (value instanceof Node) {
          td.appendChild(value);
        } else {
          td.textContent = value == null || value === "" ? "—" : String(value);
        }
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });
    el.appendChild(thead);
    el.appendChild(tbody);
    wrap.appendChild(el);
    return wrap;
  }

  function initFaculty() {
    host = createHost(
      "Live attendance register",
      "Sessions saved in MySQL. Finalized registers are locked; changes require an approved correction."
    );
    if (!host) {
      return;
    }
    host.innerHTML =
      '<div data-att-workflow></div>' +
      '<div class="nx-actions" data-att-session><p>Loading session status…</p></div>' +
      '<div class="nx-form-grid">' +
      '<label>Subject<select data-att-subject></select></label>' +
      '<label>Semester<select data-att-semester></select></label>' +
      '<label>Section<select data-att-section></select></label>' +
      '<label>Session<select data-att-session-select></select></label>' +
      "</div>" +
      '<div class="nx-form-grid">' +
      '<label>Date<input type="date" data-att-date></label>' +
      '<label>Start time<input type="time" data-att-start value="09:00"></label>' +
      '<label>End time<input type="time" data-att-end></label>' +
      '<label>Type<select data-att-type><option value="lecture">Lecture</option><option value="lab">Lab</option>' +
      '<option value="tutorial">Tutorial</option><option value="other">Other</option></select></label>' +
      "</div>" +
      '<label>Topic<input type="text" data-att-topic maxlength="200" placeholder="Lecture topic"></label>' +
      '<div class="nx-actions">' +
      '<button class="nx-btn nx-btn--secondary" type="button" data-att-create>Create session</button>' +
      '<button class="nx-btn nx-btn--primary" type="button" data-att-save>Save attendance</button>' +
      '<button class="nx-btn nx-btn--primary" type="button" data-att-finalize>Finalize register</button>' +
      "</div>" +
      '<div data-att-roster></div>' +
      '<section class="nx-correction-panel" data-att-correction hidden>' +
      '<h3>Request a correction to finalized attendance</h3>' +
      '<p>Finalized records are locked. Submit a reason; an Administrator decides whether the change is applied.</p>' +
      '<div class="nx-form-grid">' +
      '<label>Student record<select data-att-correction-record></select></label>' +
      '<label>Requested status<select data-att-correction-status>' +
      '<option value="present">Present</option><option value="absent">Absent</option>' +
      '<option value="late">Late</option><option value="excused">Excused</option></select></label>' +
      "</div>" +
      '<label>Reason<input type="text" data-att-correction-reason maxlength="255" placeholder="Why should this record change?"></label>' +
      '<div class="nx-actions"><button class="nx-btn nx-btn--primary" type="button" data-att-correction-submit>Submit correction request</button></div>' +
      "</section>";

    var subjectSelect = host.querySelector("[data-att-subject]");
    var semesterSelect = host.querySelector("[data-att-semester]");
    var sectionSelect = host.querySelector("[data-att-section]");
    var sessionSelect = host.querySelector("[data-att-session-select]");
    var rosterTarget = host.querySelector("[data-att-roster]");
    var saveButton = host.querySelector("[data-att-save]");
    var finalizeButton = host.querySelector("[data-att-finalize]");
    var correctionPanel = host.querySelector("[data-att-correction]");
    var state = { options: null, session: null, rows: [] };

    function selection() {
      return {
        subject_id: subjectSelect.value,
        semester_id: semesterSelect.value,
        section: sectionSelect.value,
      };
    }

    function allMarked() {
      return state.rows.length > 0 && state.rows.every(function (student) {
        return !!student.status;
      });
    }

    function renderStatus() {
      var target = host.querySelector("[data-att-session]");
      var finalized = !!state.session && state.session.status === "finalized";
      target.innerHTML = "";
      target.appendChild(statusBadge(finalized ? "finalized" : "draft"));
      var note = document.createElement("span");
      note.textContent = finalized
        ? "Saved on " + String(state.session.submitted_at || "").slice(0, 19).replace("T", " ") +
          ". This register is read-only."
        : (state.session
          ? "Session " + state.session.session_id + " · edits are allowed while the register is a draft."
          : "Create or select a session to begin.");
      target.appendChild(note);

      var flow = host.querySelector("[data-att-workflow]");
      flow.innerHTML = "";
      flow.appendChild(workflow([
        ["Create session", state.session ? "done" : "active"],
        ["Mark every student", !state.session ? "todo" : (allMarked() ? "done" : "active")],
        ["Finalize register", finalized ? "done" : (allMarked() ? "active" : "todo")],
        ["Corrections by approval", finalized ? "active" : "todo"],
      ]));
      saveButton.disabled = finalized;
      finalizeButton.disabled = !state.session || finalized || !allMarked();
      correctionPanel.hidden = !finalized;
    }

    function loadSessions() {
      var chosen = selection();
      if (!chosen.subject_id || !chosen.semester_id || !chosen.section) {
        fillSelect(sessionSelect, [], null, "session_id", "Select session");
        return Promise.resolve([]);
      }
      return getJson(
        "/api/attendance/faculty/sessions?subject_id=" + encodeURIComponent(chosen.subject_id) +
        "&semester_id=" + encodeURIComponent(chosen.semester_id) +
        "&section=" + encodeURIComponent(chosen.section)
      ).then(function (payload) {
        fillSelect(
          sessionSelect,
          payload.sessions || [],
          null,
          "session_id",
          "Select or create a session"
        );
        (payload.sessions || []).forEach(function (session) {
          var opt = Array.prototype.find.call(sessionSelect.options, function (item) {
            return item.value === String(session.session_id);
          });
          if (opt) {
            opt.textContent = session.session_date + " " + session.start_time + " · " +
              (session.topic || "Session") + " · " + session.status;
          }
        });
        return payload.sessions || [];
      }).catch(function () {
        fillSelect(sessionSelect, [], null, "session_id", "Session list unavailable");
        return [];
      });
    }

    function loadRoster() {
      var chosen = selection();
      if (!chosen.subject_id || !chosen.semester_id || !chosen.section) {
        state.session = null;
        state.rows = [];
        rosterTarget.innerHTML = "<p>Choose a subject, semester and section to load enrolled students.</p>";
        renderStatus();
        return;
      }
      var query =
        "?subject_id=" + encodeURIComponent(chosen.subject_id) +
        "&semester_id=" + encodeURIComponent(chosen.semester_id) +
        "&section=" + encodeURIComponent(chosen.section) +
        (sessionSelect.value ? "&session_id=" + encodeURIComponent(sessionSelect.value) : "");
      getJson("/api/attendance/faculty/roster" + query)
        .then(function (payload) {
          state.session = payload.session || null;
          state.rows = payload.students || [];
          var finalized = !!state.session && state.session.status === "finalized";
          var rows = state.rows.map(function (student) {
            var select = document.createElement("select");
            select.appendChild(option("", "Not marked", !student.status));
            ["present", "absent", "late", "excused"].forEach(function (status) {
              select.appendChild(option(status, status[0].toUpperCase() + status.slice(1), student.status === status));
            });
            select.disabled = finalized;
            select.setAttribute("data-status-enrolment", String(student.enrolment_id));
            var remarks = document.createElement("input");
            remarks.type = "text";
            remarks.maxLength = 255;
            remarks.value = student.remarks || "";
            remarks.readOnly = finalized;
            remarks.setAttribute("data-remarks-enrolment", String(student.enrolment_id));
            return [
              student.usn,
              (student.first_name || "") + " " + (student.last_name || ""),
              student.enrolment_status === "completed"
                ? badge("Completed", "info")
                : badge("Enrolled", "success"),
              select,
              remarks,
              statusBadge(student.status || "unmarked"),
            ];
          });
          rosterTarget.innerHTML = "";
          rosterTarget.appendChild(
            table(["USN", "Student", "Enrolment", "Status", "Remarks", "Saved state"], rows)
          );
          fillSelect(
            host.querySelector("[data-att-correction-record]"),
            state.rows.filter(function (student) { return !!student.attendance_id; }).map(function (student) {
              return {
                value: student.attendance_id,
                label: student.usn + " · " + (state.session ? state.session.session_date : "session"),
              };
            }),
            "label",
            "value",
            "Select a saved record"
          );
          renderStatus();
        })
        .catch(function (error) {
          state.session = null;
          state.rows = [];
          var status = error && error.status;
          var message = "The enrolled student list could not be loaded.";
          if (status === 401) {
            message = "Your session has expired. Sign in again to view the register.";
          } else if (status === 403) {
            message = "You are not assigned to this class, so its register is not available.";
          } else if (status === 404) {
            message = "The attendance service is not available on this server. Ask an administrator to restart the application.";
          } else if (status >= 500 || status == null) {
            message = "The attendance service could not be reached. Try again shortly.";
          }
          rosterTarget.innerHTML = "<p>" + message + "</p>";
          renderStatus();
        });
    }

    function refresh() {
      loadSessions().then(loadRoster);
    }

    getJson("/api/attendance/faculty/options")
      .then(function (payload) {
        state.options = payload;
        fillSelect(
          subjectSelect,
          payload.subjects || [],
          "subject_name",
          "subject_id",
          "Select subject"
        );
        (payload.subjects || []).forEach(function (subject) {
          var opt = Array.prototype.find.call(subjectSelect.options, function (item) {
            return item.value === String(subject.subject_id);
          });
          if (opt) {
            opt.textContent = subject.subject_code + " · " + subject.subject_name;
          }
        });
        fillSelect(
          semesterSelect,
          payload.semesters || [],
          null,
          "semester_id",
          "Select semester"
        );
        (payload.semesters || []).forEach(function (semester) {
          var opt = Array.prototype.find.call(semesterSelect.options, function (item) {
            return item.value === String(semester.semester_id);
          });
          if (opt) {
            opt.textContent = "Semester " + semester.semester_number + " · " + semester.term_label + " · " + semester.year_label;
          }
        });
        fillSelect(sectionSelect, (payload.sections || []).map(function (item) {
          return { value: item.section, label: "Section " + item.section };
        }), "label", "value", "Select section");
        refresh();
      })
      .catch(function () {
        host.innerHTML = "<p>Live attendance options could not be loaded. Please reload the page.</p>";
      });

    [subjectSelect, semesterSelect, sectionSelect].forEach(function (select) {
      select.addEventListener("change", refresh);
    });
    sessionSelect.addEventListener("change", loadRoster);

    host.querySelector("[data-att-create]").addEventListener("click", function () {
      var chosen = selection();
      var body = {
        subject_id: chosen.subject_id,
        semester_id: chosen.semester_id,
        section: chosen.section,
        session_date: host.querySelector("[data-att-date]").value,
        start_time: host.querySelector("[data-att-start]").value,
        end_time: host.querySelector("[data-att-end]").value,
        session_type: host.querySelector("[data-att-type]").value,
        topic: host.querySelector("[data-att-topic]").value,
      };
      if (!body.session_date || !body.subject_id || !body.semester_id || !body.section) {
        toast("Session not created", "Choose a subject, semester, section and date.", true);
        return;
      }
      postJson("/api/attendance/faculty/sessions", "POST", body)
        .then(function (result) {
          if (result.ok) {
            toast("Session created", "The attendance session was saved to MySQL.");
            loadSessions().then(function () {
              sessionSelect.value = String(result.payload.session_id);
              loadRoster();
            });
          } else {
            toast("Session not created", result.payload.message || "Please check the details.", true);
          }
        })
        .catch(function () {
          toast("Session not created", "The server could not save the session.", true);
        });
    });

    host.querySelector("[data-att-save]").addEventListener("click", function () {
      if (!sessionSelect.value) {
        toast("Attendance not saved", "Create or select an attendance session first.", true);
        return;
      }
      if (state.session && state.session.status === "finalized") {
        toast("Attendance not saved", "This register is finalized. Submit a correction request instead.", true);
        return;
      }
      var records = [];
      host.querySelectorAll("[data-status-enrolment]").forEach(function (select) {
        if (!select.value) {
          return;
        }
        var enrolmentId = select.getAttribute("data-status-enrolment");
        var remarks = host.querySelector('[data-remarks-enrolment="' + enrolmentId + '"]');
        records.push({
          enrolment_id: Number(enrolmentId),
          status: select.value,
          remarks: remarks ? remarks.value : "",
        });
      });
      if (!records.length) {
        toast("Attendance not saved", "No students have been marked in this register.", true);
        return;
      }
      postJson("/api/attendance/faculty/save", "POST", {
        session_id: Number(sessionSelect.value),
        records: records,
        reason: "Attendance register submission",
      })
        .then(function (result) {
          if (result.ok) {
            toast(
              "Attendance saved",
              result.payload.inserted + " saved, " + result.payload.updated + " updated in MySQL."
            );
            loadRoster();
          } else {
            toast("Attendance not saved", result.payload.message || "The save was rejected.", true);
          }
        })
        .catch(function () {
          toast("Attendance not saved", "The server could not save attendance.", true);
        });
    });

    finalizeButton.addEventListener("click", function () {
      if (!sessionSelect.value) {
        toast("Not finalized", "Select a session first.", true);
        return;
      }
      if (!window.confirm("Finalize this register? Every enrolled student must be marked and direct edits will then be locked.")) {
        return;
      }
      postJson("/api/attendance/faculty/finalize", "POST", { session_id: Number(sessionSelect.value) })
        .then(function (result) {
          if (result.ok) {
            toast("Register finalized", "The finalized state and audit entry were saved to MySQL.");
            refresh();
          } else {
            toast("Not finalized", result.payload.message || result.payload.description || "The server rejected finalization.", true);
          }
        })
        .catch(function () {
          toast("Not finalized", "The server could not finalize the register.", true);
        });
    });

    host.querySelector("[data-att-correction-submit]").addEventListener("click", function () {
      var attendanceId = host.querySelector("[data-att-correction-record]").value;
      var reason = host.querySelector("[data-att-correction-reason]").value.trim();
      if (!attendanceId || !reason) {
        toast("Request not sent", "Select a record and enter a reason.", true);
        return;
      }
      postJson("/api/attendance/correction-requests", "POST", {
        attendance_id: Number(attendanceId),
        status: host.querySelector("[data-att-correction-status]").value,
        reason: reason,
      })
        .then(function (result) {
          if (result.ok) {
            toast("Request submitted", "The request is pending Admin review.");
            host.querySelector("[data-att-correction-reason]").value = "";
            refresh();
          } else {
            toast("Request not sent", result.payload.message || result.payload.description || "The server rejected the request.", true);
          }
        })
        .catch(function () {
          toast("Request not sent", "The server could not save the request.", true);
        });
    });

    if (window.GMURealtime) {
      window.GMURealtime.on(function (event) {
        if (event.event_type && event.event_type.indexOf("attendance.") === 0) {
          refresh();
        }
      });
    }
  }

  function initStudent() {
    host = createHost("My live attendance", "Personal records served from MySQL. Nobody else can open this view.");
    if (!host) {
      return;
    }
    host.innerHTML =
      '<div data-att-workflow></div>' +
      '<p>You can only see your own attendance. Corrections to finalized records are requests until an Administrator approves them.</p>' +
      '<div data-att-stats><p>Loading your records…</p></div>' +
      '<div data-att-history></div>' +
      '<section class="nx-correction-panel" data-att-correction>' +
      '<h3>Request a correction</h3>' +
      '<div class="nx-form-grid">' +
      '<label>Finalized record<select data-att-correction-record></select></label>' +
      '<label>Requested status<select data-att-correction-status>' +
      '<option value="present">Present</option><option value="absent">Absent</option>' +
      '<option value="late">Late</option><option value="excused">Excused</option></select></label>' +
      "</div>" +
      '<label>Reason<input type="text" data-att-correction-reason maxlength="255" placeholder="Why should this record change?"></label>' +
      '<div class="nx-actions"><button class="nx-btn nx-btn--primary" type="button" data-att-correction-submit>Submit request</button></div>' +
      "</section>" +
      '<div data-att-requests></div>';

    var recordSelect = host.querySelector("[data-att-correction-record]");

    function renderFlow(payload) {
      var hasFinalized = (payload.history || []).some(function (row) {
        return row.session_status === "finalized";
      });
      var flow = host.querySelector("[data-att-workflow]");
      flow.innerHTML = "";
      flow.appendChild(workflow([
        ["Your saved records", "done"],
        ["Self-service view only", "done"],
        ["Correction requests", hasFinalized ? "active" : "todo"],
        ["Admin decision", "todo"],
      ]));
    }

    function loadRequests() {
      getJson("/api/attendance/correction-requests")
        .then(function (payload) {
          var rows = (payload.requests || []).map(function (row) {
            return [
              String(row.created_at).slice(0, 19).replace("T", " "),
              row.subject_code + " · " + row.session_date,
              row.current_status,
              row.requested_status,
              row.reason,
              statusBadge(row.status),
            ];
          });
          var target = host.querySelector("[data-att-requests]");
          target.innerHTML = "";
          target.appendChild(heading("My correction requests"));
          target.appendChild(table(["Requested", "Session", "Current", "Requested", "Reason", "Status"], rows));
        })
        .catch(function () {
          host.querySelector("[data-att-requests]").innerHTML = "<p>Your correction requests could not be loaded.</p>";
        });
    }

    function load() {
      getJson("/api/attendance/student/summary")
        .then(function (payload) {
          var summary = payload.summary || {};
          var cards = [
            ["Conducted sessions", summary.total || 0],
            ["Marked records", summary.marked || 0],
            ["Present", summary.present || 0],
            ["Absent", summary.absent || 0],
            ["Attendance", payload.percentage == null ? "Rule not configured" : payload.percentage + "%"],
          ];
          var html = '<div class="nx-stat-grid">';
          cards.forEach(function (card) {
            html += '<div class="nx-stat"><span>' + card[0] + "</span><strong>" + card[1] + "</strong></div>";
          });
          html += "</div>";
          if (!payload.policy_configured) {
            html += "<p><strong>No minimum rule:</strong> an administrator has not configured a shortage threshold, so no shortage is assumed.</p>";
          } else if ((payload.warnings || []).length) {
            html += "<p><strong>Shortage warning:</strong> " + payload.warnings.length + " subject(s) are below the configured threshold of " +
              payload.policy.minimum_percentage + "%.</p>";
          }
          host.querySelector("[data-att-stats]").innerHTML = html;

          var subjects = (payload.subjects || []).map(function (subject) {
            return [
              subject.subject_code,
              subject.subject_name,
              subject.total,
              subject.marked,
              subject.present,
              subject.absent,
              subject.late,
              subject.percentage == null ? "—" : subject.percentage + "%",
              subject.shortage ? statusBadge("shortage") : statusBadge("ok"),
            ];
          });
          var subjectTarget = document.createElement("div");
          subjectTarget.appendChild(heading("Subject summary"));
          subjectTarget.appendChild(
            table(["Code", "Subject", "Conducted", "Marked", "Present", "Absent", "Late", "Percentage", "Status"], subjects)
          );

          var history = (payload.history || []).map(function (row) {
            return [
              row.session_date,
              row.subject_code + " · " + row.subject_name,
              statusBadge(row.session_status),
              statusBadge(row.status),
              row.remarks,
            ];
          });
          var historyTarget = document.createElement("div");
          historyTarget.appendChild(heading("My attendance history"));
          historyTarget.appendChild(table(["Date", "Subject", "Session", "My status", "Remarks"], history));

          var list = host.querySelector("[data-att-history]");
          list.innerHTML = "";
          list.appendChild(subjectTarget);
          list.appendChild(historyTarget);

          var selectable = (payload.history || []).filter(function (row) {
            return row.session_status === "finalized";
          });
          fillSelect(
            recordSelect,
            selectable.map(function (row) {
              return {
                value: row.attendance_id,
                label: row.session_date + " · " + row.subject_code + " · " + row.status,
              };
            }),
            "label",
            "value",
            selectable.length ? "Select a finalized record" : "No finalized records available"
          );
          recordSelect.disabled = selectable.length === 0;
          renderFlow(payload);
        })
        .catch(function () {
          host.querySelector("[data-att-stats]").innerHTML = "<p>Your attendance records could not be loaded.</p>";
        });
    }

    load();
    loadRequests();
    host.querySelector("[data-att-correction-submit]").addEventListener("click", function () {
      var attendanceId = recordSelect.value;
      var reason = host.querySelector("[data-att-correction-reason]").value.trim();
      if (!attendanceId || !reason) {
        toast("Request not sent", "Select a finalized record and enter a reason.", true);
        return;
      }
      postJson("/api/attendance/correction-requests", "POST", {
        attendance_id: Number(attendanceId),
        status: host.querySelector("[data-att-correction-status]").value,
        reason: reason,
      })
        .then(function (result) {
          if (result.ok) {
            toast("Request submitted", "An Administrator will review your reason.");
            host.querySelector("[data-att-correction-reason]").value = "";
            loadRequests();
          } else {
            toast("Request not sent", result.payload.message || result.payload.description || "The server rejected the request.", true);
          }
        })
        .catch(function () {
          toast("Request not sent", "The server could not save the request.", true);
        });
    });

    if (window.GMURealtime) {
      window.GMURealtime.on(function (event) {
        if (event.event_type && event.event_type.indexOf("attendance.") === 0) {
          load();
          loadRequests();
        }
      });
    }
  }

  function initAdmin() {
    host = createHost("Live attendance oversight", "University-wide records, filters and correction history.");
    if (!host) {
      return;
    }
    host.innerHTML =
      '<div data-att-workflow></div>' +
      '<div class="nx-form-grid">' +
      '<label>Department<select data-adm-department></select></label>' +
      '<label>Semester<select data-adm-semester></select></label>' +
      '<label>Subject<select data-adm-subject></select></label>' +
      '<label>Faculty<select data-adm-faculty></select></label>' +
      '<label>Section<select data-adm-section></select></label>' +
      '<label>Session state<select data-adm-status><option value="">All states</option>' +
      '<option value="draft">Draft</option><option value="finalized">Finalized</option></select></label>' +
      '<label>From<input type="date" data-adm-from></label>' +
      '<label>To<input type="date" data-adm-to></label>' +
      "</div>" +
      '<div class="nx-actions"><button class="nx-btn nx-btn--primary" type="button" data-adm-apply>Apply filters</button>' +
      '<a class="nx-btn nx-btn--secondary" href="/api/attendance/admin/export.csv" data-adm-export>Export CSV</a></div>' +
      '<section class="nx-attendance-policy" data-att-policy>' +
      '<h3>Shortage rule (Admin configuration)</h3>' +
      '<p>No threshold is assumed. Shortage reports stay empty until an administrator saves a rule.</p>' +
      '<div class="nx-form-grid">' +
      '<label>Minimum attendance (%)<input type="number" data-policy-min min="0" max="100" step="0.01" required></label>' +
      '<label class="nx-check"><input type="checkbox" data-policy-late> Count late as present</label>' +
      '<label class="nx-check"><input type="checkbox" data-policy-excused> Count excused as present</label>' +
      "</div>" +
      '<label>Notes<input type="text" data-policy-notes maxlength="255" placeholder="Optional rule context"></label>' +
      '<div class="nx-actions"><button class="nx-btn nx-btn--primary" type="button" data-policy-save>Save shortage rule</button></div>' +
      "</section>" +
      '<div data-adm-requests></div>' +
      '<div data-adm-enrolments></div>' +
      '<div data-adm-content></div>';

    var content = host.querySelector("[data-adm-content]");
    var selects = {
      department_id: host.querySelector("[data-adm-department]"),
      semester_id: host.querySelector("[data-adm-semester]"),
      subject_id: host.querySelector("[data-adm-subject]"),
      faculty_id: host.querySelector("[data-adm-faculty]"),
      section: host.querySelector("[data-adm-section]"),
      status: host.querySelector("[data-adm-status]"),
    };

    function filters() {
      var result = {};
      Object.keys(selects).forEach(function (key) {
        if (selects[key].value) {
          result[key] = selects[key].value;
        }
      });
      var from = host.querySelector("[data-adm-from]").value;
      var to = host.querySelector("[data-adm-to]").value;
      if (from) { result.date_from = from; }
      if (to) { result.date_to = to; }
      return result;
    }

    function populatePolicy(policy) {
      host.querySelector("[data-policy-min]").value = policy ? policy.minimum_percentage : "";
      host.querySelector("[data-policy-late]").checked = policy ? !!policy.count_late_as_present : false;
      host.querySelector("[data-policy-excused]").checked = policy ? !!policy.count_excused_as_present : false;
      host.querySelector("[data-policy-notes]").value = policy && policy.notes ? policy.notes : "";
    }

    function savePolicy() {
      var raw = host.querySelector("[data-policy-min]").value;
      var minimum = Number(raw);
      if (raw === "" || !isFinite(minimum) || minimum < 0 || minimum > 100) {
        toast("Rule not saved", "Enter a minimum percentage between 0 and 100.", true);
        return;
      }
      postJson("/api/attendance/admin/policy", "PUT", {
        minimum_percentage: minimum,
        count_late_as_present: host.querySelector("[data-policy-late]").checked,
        count_excused_as_present: host.querySelector("[data-policy-excused]").checked,
        notes: host.querySelector("[data-policy-notes]").value,
      }).then(function (result) {
        if (result.ok) {
          toast("Shortage rule saved", "The Admin rule was stored in MySQL.");
          load();
        } else {
          toast("Rule not saved", result.payload.message || "The server rejected the rule.", true);
        }
      }).catch(function () {
        toast("Rule not saved", "The server could not save the rule.", true);
      });
    }

    function review(id, decision) {
      var note = host.querySelector('[data-decision-note="' + id + '"]');
      if (!window.confirm((decision === "approve" ? "Approve" : "Reject") + " this correction request?")) {
        return;
      }
      postJson("/api/attendance/correction-requests/" + id + "/review", "POST", {
        decision: decision,
        decision_note: note ? note.value.trim() : "",
      }).then(function (result) {
        if (result.ok) {
          toast("Request reviewed", "The decision, audit entry and any approved change were saved to MySQL.");
          load();
        } else {
          toast("Request not reviewed", result.payload.message || result.payload.description || "The server rejected the decision.", true);
        }
      }).catch(function () {
        toast("Request not reviewed", "The server could not save the decision.", true);
      });
    }

    function renderRequests(requests) {
      var target = host.querySelector("[data-adm-requests]");
      target.innerHTML = "";
      target.appendChild(heading("Pending correction requests"));
      var rows = (requests || []).map(function (row) {
        var note = document.createElement("input");
        note.type = "text";
        note.maxLength = 255;
        note.placeholder = "Decision note (optional)";
        note.setAttribute("data-decision-note", String(row.request_id));
        var actions = document.createElement("div");
        actions.className = "nx-cluster";
        var approve = document.createElement("button");
        approve.type = "button";
        approve.className = "nx-btn nx-btn--primary nx-btn--sm";
        approve.textContent = "Approve";
        approve.addEventListener("click", function () { review(row.request_id, "approve"); });
        var reject = document.createElement("button");
        reject.type = "button";
        reject.className = "nx-btn nx-btn--secondary nx-btn--sm";
        reject.textContent = "Reject";
        reject.addEventListener("click", function () { review(row.request_id, "reject"); });
        actions.appendChild(approve);
        actions.appendChild(reject);
        return [
          String(row.created_at).slice(0, 19).replace("T", " "),
          row.usn + " · " + (row.first_name || "") + " " + (row.last_name || ""),
          row.subject_code + " · " + row.section,
          row.current_status + " → " + row.requested_status,
          row.reason,
          note,
          actions,
        ];
      });
      target.appendChild(table(["Requested", "Student", "Class", "Change", "Reason", "Decision note", "Action"], rows));
    }

    function loadEnrolments() {
      var query = new URLSearchParams(filters()).toString();
      var target = host.querySelector("[data-adm-enrolments]");
      getJson("/api/attendance/admin/enrolments" + (query ? "?" + query : ""))
        .then(function (payload) {
          target.innerHTML = "";
          target.appendChild(heading("Student enrolment records"));
          var rows = (payload.enrolments || []).map(function (row) {
            return [
              row.usn,
              (row.first_name || "") + " " + (row.last_name || ""),
              row.subject_code + " · " + row.subject_name,
              "Sem " + row.semester_number + " · " + row.section,
              statusBadge(row.status),
              (row.faculty_first || "") + " " + (row.faculty_last || ""),
              row.attendance_records,
            ];
          });
          target.appendChild(table(
            ["USN", "Student", "Subject", "Class", "Enrolment", "Assigned faculty", "Marks"],
            rows
          ));
        })
        .catch(function () {
          target.innerHTML = "<p>Enrolment records could not be loaded.</p>";
        });
    }

    function render(payload) {
      var stats = payload.stats || {};
      var html = '<div class="nx-stat-grid">';
      [["Sessions", stats.sessions], ["Records", stats.records], ["Present", stats.present], ["Absent", stats.absent], ["Late", stats.late]].forEach(function (card) {
        html += "<div class=\"nx-stat\"><span>" + card[0] + "</span><strong>" + (card[1] || 0) + "</strong></div>";
      });
      html += "</div>";
      if (!payload.policy) {
        html += "<p><strong>Shortage rule:</strong> not configured. Configure it below before shortage reports are generated.</p>";
      } else {
        html += "<p><strong>Shortage rule:</strong> " + payload.policy.minimum_percentage + "% minimum.</p>";
      }
      content.innerHTML = html;

      var flow = host.querySelector("[data-att-workflow]");
      flow.innerHTML = "";
      flow.appendChild(workflow([
        ["Review live sessions", "done"],
        ["Monitor marks and filters", "active"],
        ["Decide correction requests", (payload.correction_requests || []).length ? "active" : "todo"],
        ["Audit history and export", "todo"],
      ]));

      var sessionRows = (payload.sessions || []).map(function (row) {
        return [
          row.session_date,
          row.subject_code + " · " + row.subject_name,
          (row.faculty_first || "") + " " + (row.faculty_last || ""),
          row.section,
          row.total_marked,
          row.present_count,
          row.absent_count,
          row.late_count,
          statusBadge(row.status),
        ];
      });
      content.appendChild(table(["Date", "Subject", "Faculty", "Section", "Marked", "Present", "Absent", "Late", "State"], sessionRows));

      var shortageRows = (payload.shortages || []).map(function (row) {
        return [row.usn, row.student_name, row.subject_code, row.total, row.percentage + "%"];
      });
      content.appendChild(heading("Shortage report"));
      content.appendChild(table(["USN", "Student", "Subject", "Total", "Attendance"], shortageRows));

      var correctionRows = (payload.corrections || []).map(function (row) {
        return [
          String(row.corrected_at).slice(0, 19).replace("T", " "),
          row.usn,
          row.subject_code,
          row.previous_status,
          row.new_status,
          row.reason,
        ];
      });
      content.appendChild(heading("Corrections and audit history"));
      content.appendChild(table(["When", "USN", "Subject", "From", "To", "Reason"], correctionRows));
      renderRequests(payload.correction_requests || []);
      loadEnrolments();
    }

    function load() {
      var query = new URLSearchParams(filters()).toString();
      host.querySelector("[data-adm-export]").href = "/api/attendance/admin/export.csv" + (query ? "?" + query : "");
      getJson("/api/attendance/admin/overview" + (query ? "?" + query : ""))
        .then(render)
        .catch(function () {
          content.innerHTML = "<p>Live attendance records could not be loaded.</p>";
        });
    }

    getJson("/api/attendance/admin/overview")
      .then(function (payload) {
        var options = payload.options || {};
        fillSelect(selects.department_id, options.departments || [], "department_name", "department_id", "All departments");
        fillSelect(selects.semester_id, options.semesters || [], null, "semester_id", "All semesters");
        (options.semesters || []).forEach(function (semester) {
          var opt = Array.prototype.find.call(selects.semester_id.options, function (item) {
            return item.value === String(semester.semester_id);
          });
          if (opt) {
            opt.textContent = "Semester " + semester.semester_number + " · " + semester.term_label + " · " + semester.year_label;
          }
        });
        fillSelect(selects.subject_id, options.subjects || [], "subject_name", "subject_id", "All subjects");
        (options.subjects || []).forEach(function (subject) {
          var opt = Array.prototype.find.call(selects.subject_id.options, function (item) {
            return item.value === String(subject.subject_id);
          });
          if (opt) {
            opt.textContent = subject.subject_code + " · " + subject.subject_name;
          }
        });
        fillSelect(selects.faculty_id, options.faculty || [], null, "faculty_id", "All faculty");
        (options.faculty || []).forEach(function (faculty) {
          var opt = Array.prototype.find.call(selects.faculty_id.options, function (item) {
            return item.value === String(faculty.faculty_id);
          });
          if (opt) {
            opt.textContent = (faculty.first_name || "") + " " + (faculty.last_name || "") + " · " + faculty.employee_id;
          }
        });
        fillSelect(selects.section, options.sections || [], "section", "section", "All sections");
        populatePolicy(payload.policy);
        render(payload);
      })
      .catch(function () {
        content.innerHTML = "<p>Live attendance options could not be loaded.</p>";
      });

    host.querySelector("[data-adm-apply]").addEventListener("click", load);
    host.querySelector("[data-policy-save]").addEventListener("click", savePolicy);

    if (window.GMURealtime) {
      window.GMURealtime.on(function (event) {
        if (event.event_type && event.event_type.indexOf("attendance.") === 0) {
          load();
        }
      });
    }
  }

  function boot() {
    if (role === "faculty") { initFaculty(); }
    else if (role === "student") { initStudent(); }
    else if (role === "admin") { initAdmin(); }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();

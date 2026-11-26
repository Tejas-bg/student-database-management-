/* ==========================================================================
   Examination and Results workspaces

   Socket.IO is used ONLY to show a refresh notice. Every record displayed here
   is fetched from the server over an authenticated HTTP request, and no mark,
   grade or personal value is ever rendered from a broadcast payload.
   ========================================================================== */

(function () {
  "use strict";

  var page = document.body.getAttribute("data-exam-page") || "";
  var role = document.body.getAttribute("data-exam-role") || "";
  var examId = document.body.getAttribute("data-exam-id") || "";
  var csrf = window.GMU_EXAM_Csrf || "";

  function api(path, options) {
    options = options || {};
    var settings = {
      method: options.method || "GET",
      credentials: "same-origin",
      headers: { "X-CSRF-Token": csrf, "Accept": "application/json" },
    };
    if (options.body) {
      settings.headers["Content-Type"] = "application/json";
      settings.body = JSON.stringify(options.body);
    }
    return fetch(path, settings).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (data) {
        if (!response.ok) {
          var message = data.description || data.error || "Request failed";
          if (Array.isArray(data.errors)) {
            message += ": " + data.errors.join(" ");
          }
          throw new Error(message);
        }
        return data;
      });
    });
  }

  function cell(row, key) {
    var td = document.createElement("td");
    td.textContent = row[key] === null || row[key] === undefined ? "" : String(row[key]);
    return td;
  }

  function renderRows(target, rows, columns, emptyMessage) {
    var body = document.querySelector(target);
    if (!body) { return; }
    body.textContent = "";
    if (!rows || !rows.length) {
      var tr = document.createElement("tr");
      var td = document.createElement("td");
      td.colSpan = columns;
      td.textContent = emptyMessage;
      tr.appendChild(td);
      body.appendChild(tr);
      return;
    }
    rows.forEach(function (row) {
      body.appendChild(row);
    });
  }

  function textRow(values) {
    var tr = document.createElement("tr");
    values.forEach(function (value) {
      var td = document.createElement("td");
      td.textContent = value === null || value === undefined || value === "" ? "—" : String(value);
      tr.appendChild(td);
    });
    return tr;
  }

  function statusText(config) {
    if (!config) { return "Loading…"; }
    if (config.valid) { return "Complete — results may be computed and published."; }
    return "Not ready — " + (config.reason || "grading rules are incomplete") + " No grade has been invented.";
  }

  function setText(selector, value) {
    var node = document.querySelector(selector);
    if (node) { node.textContent = value; }
  }

  function showError(error) {
    setText("[data-exam-status-text]", error.message || String(error));
    if (window.console && console.error) { console.error(error); }
  }

  // -------------------------------------------------------------------------
  // List page
  // -------------------------------------------------------------------------

  function loadList() {
    api("/api/exams/list").then(function (data) {
      setText("#grading-status-text", statusText(data.grading));
      var rows = (data.exams || []).map(function (exam) {
        var tr = textRow([
          exam.exam_name,
          exam.subject_code,
          exam.semester_number,
          exam.max_marks,
          exam.is_published ? "Yes" : "No",
        ]);
        var actions = document.createElement("td");
        var link = document.createElement("a");
        link.className = "nx-btn nx-btn--ghost nx-btn--sm";
        link.href = "/exams/" + exam.exam_id + "/";
        link.textContent = "Open";
        actions.appendChild(link);
        tr.appendChild(actions);
        return tr;
      });
      renderRows("[data-exam-rows]", rows, 6, "No exams found.");
    }).catch(showError);
  }

  function setupList() {
    var createButton = document.querySelector("[data-exam-open-create]");
    var panel = document.querySelector("[data-exam-create-panel]");
    if (createButton && panel) {
      createButton.addEventListener("click", function () {
        panel.hidden = !panel.hidden;
      });
    }
    var form = document.querySelector("[data-exam-create-form]");
    if (form) {
      form.addEventListener("submit", function (event) {
        event.preventDefault();
        var data = {};
        Array.prototype.forEach.call(form.elements, function (element) {
          if (element.name) { data[element.name] = element.value; }
        });
        api("/api/exams/create", { method: "POST", body: data })
          .then(function () { window.location.reload(); })
          .catch(showError);
      });
    }
    loadList();
  }

  // -------------------------------------------------------------------------
  // Grading configuration page
  // -------------------------------------------------------------------------

  function loadGrading() {
    api("/api/exams/grading").then(function (data) {
      setText("#grading-status-text", statusText(data));
      var rows = (data.bands || []).map(function (band) {
        var tr = textRow([
          band.min_percentage,
          band.max_percentage,
          band.grade_label,
          band.grade_point,
          band.is_pass ? "Yes" : "No",
          band.sort_order,
        ]);
        var actions = document.createElement("td");
        var button = document.createElement("button");
        button.type = "button";
        button.className = "nx-btn nx-btn--danger nx-btn--sm";
        button.textContent = "Delete";
        button.addEventListener("click", function () {
          if (!window.confirm("Delete this grade band?")) { return; }
          api("/api/exams/grading/bands/" + band.band_id, { method: "DELETE" })
            .then(loadGrading)
            .catch(showError);
        });
        actions.appendChild(button);
        tr.appendChild(actions);
        return tr;
      });
      renderRows("[data-exam-bands]", rows, 7, "No grade bands configured. Define the complete scale below.");
    }).catch(showError);
  }

  function setupGrading() {
    var form = document.querySelector("[data-exam-band-form]");
    if (form) {
      form.addEventListener("submit", function (event) {
        event.preventDefault();
        var data = {};
        Array.prototype.forEach.call(form.elements, function (element) {
          if (element.name) { data[element.name] = element.value; }
        });
        api("/api/exams/grading/bands", { method: "POST", body: data })
          .then(loadGrading)
          .catch(showError);
      });
    }
    loadGrading();
  }

  // -------------------------------------------------------------------------
  // Exam detail / marks entry
  // -------------------------------------------------------------------------

  function loadRoster() {
    api("/api/exams/" + examId + "/roster").then(function (data) {
      setText("#exam-grading-note", statusText(data.grading));
      var rows = (data.students || []).map(function (student) {
        var tr = document.createElement("tr");
        var name = document.createElement("td");
        name.textContent = student.first_name + " " + student.last_name;
        tr.appendChild(name);
        tr.appendChild(cell(student, "section"));

        var marksCell = document.createElement("td");
        var input = document.createElement("input");
        input.className = "nx-input";
        input.type = "number";
        input.min = "0";
        input.step = "0.01";
        input.setAttribute("data-mark-enrolment", String(student.enrolment_id));
        var existing = data.semester_marks[String(student.enrolment_id)] ||
          data.semester_marks[student.enrolment_id];
        if (existing) { input.value = existing.marks_obtained; }
        marksCell.appendChild(input);
        tr.appendChild(marksCell);

        var absentCell = document.createElement("td");
        var checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.setAttribute("data-mark-absent", String(student.enrolment_id));
        if (existing && existing.result_status === "absent") { checkbox.checked = true; }
        absentCell.appendChild(checkbox);
        tr.appendChild(absentCell);
        return tr;
      });
      renderRows("[data-exam-roster]", rows, 4, "No enrolled students in this scope.");
    }).catch(showError);
  }

  function setupDetail() {
    var form = document.querySelector("[data-exam-marks-form]");
    if (form) {
      form.addEventListener("submit", function (event) {
        event.preventDefault();
        var semesterMarks = [];
        Array.prototype.forEach.call(
          document.querySelectorAll("[data-mark-enrolment]"),
          function (input) {
            var enrolmentId = input.getAttribute("data-mark-enrolment");
            var absentNode = document.querySelector(
              "[data-mark-absent='" + enrolmentId + "']"
            );
            var value = input.value.trim();
            if (!value && !(absentNode && absentNode.checked)) { return; }
            var item = { enrolment_id: Number(enrolmentId), absent: !!(absentNode && absentNode.checked) };
            if (value) { item.marks_obtained = value; }
            else { item.marks_obtained = 0; }
            semesterMarks.push(item);
          }
        );
        if (!semesterMarks.length) {
          window.alert("Enter at least one mark.");
          return;
        }
        api("/api/exams/" + examId + "/marks", {
          method: "POST",
          body: { semester_marks: semesterMarks },
        }).then(function () { window.location.reload(); }).catch(showError);
      });
    }

    var publish = document.querySelector("[data-exam-publish]");
    if (publish) {
      publish.addEventListener("click", function () {
        if (!window.confirm("Publish these results to students?")) { return; }
        api("/api/exams/" + examId + "/publish", { method: "POST" })
          .then(function () { window.location.reload(); })
          .catch(showError);
      });
    }
    var unpublish = document.querySelector("[data-exam-unpublish]");
    if (unpublish) {
      unpublish.addEventListener("click", function () {
        api("/api/exams/" + examId + "/unpublish", { method: "POST" })
          .then(function () { window.location.reload(); })
          .catch(showError);
      });
    }
    loadRoster();
  }

  // -------------------------------------------------------------------------
  // Student results
  // -------------------------------------------------------------------------

  function loadResults() {
    api("/api/exams/student/results").then(function (data) {
      var rows = (data.results || []).map(function (result) {
        return textRow([
          result.exam_name,
          result.subject_code,
          result.semester_number,
          result.marks_obtained + " / " + result.max_marks,
          result.grade || "—",
          result.result_status,
        ]);
      });
      renderRows("[data-exam-results]", rows, 6, "No published results are available yet.");
    }).catch(showError);
  }

  // -------------------------------------------------------------------------
  // Realtime notice — never renders payload data
  // -------------------------------------------------------------------------

  function startRealtimeNotice() {
    var notice = document.querySelector("[data-exam-notice]");
    if (!notice || !window.GMURealtime || typeof window.GMURealtime.on !== "function") {
      return;
    }
    var refresh = notice.querySelector("[data-exam-refresh]");
    if (refresh) {
      refresh.addEventListener("click", function () { window.location.reload(); });
    }
    window.GMURealtime.on(function (event) {
      if (!event || typeof event.event_type !== "string") { return; }
      if (event.event_type.indexOf("exam.") === 0 || event.event_type.indexOf("grading.") === 0) {
        notice.hidden = false;
      }
    });
  }

  function start() {
    if (page === "list") { setupList(); }
    else if (page === "grading") { setupGrading(); }
    else if (page === "detail") { setupDetail(); }
    else if (page === "results") { loadResults(); }
    startRealtimeNotice();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();

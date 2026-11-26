/* ==========================================================================
   GM University Management System — live Feedback workspace wiring.

   Student forms, Admin cycle management and Faculty aggregates all come from
   MySQL-backed APIs. Anonymous/identified handling is decided by the cycle
   configuration on the server; this script never sends an identity preference
   and never renders student identifiers in aggregate views.
   ========================================================================== */

(function () {
  "use strict";

  var role = document.body.getAttribute("data-role");
  var page = document.body.getAttribute("data-page");
  if (page !== "feedback") {
    return;
  }

  var csrfToken = null;

  function toast(title, message, error) {
    if (window.GMU && typeof window.GMU.toast === "function") {
      window.GMU.toast(title, message, error ? { variant: "error" } : undefined);
    }
  }

  function hideStatic(pageRoot) {
    Array.prototype.forEach.call(pageRoot.children, function (node) {
      if (node.classList.contains("nx-breadcrumb") || node.classList.contains("nx-feedback-live")) {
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
    section.className = "nx-card nx-feedback-live";
    section.setAttribute("data-feedback-live", "true");
    section.innerHTML =
      '<div class="nx-card__body">' +
      '<h2 class="nx-card__title">' + title + "</h2>" +
      '<p class="nx-card__subtitle">' + subtitle + "</p>" +
      '<div data-feedback-content><p>Loading live feedback records…</p></div>' +
      "</div>";
    pageRoot.insertBefore(section, pageRoot.firstChild);
    return section.querySelector("[data-feedback-content]");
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

  function apiError(message, status) {
    var error = new Error(message);
    error.name = "FeedbackApiError";
    error.status = status;
    return error;
  }

  function getJson(url) {
    return fetch(url, { credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (response) {
        if (response.ok) {
          return response.json();
        }
        return response.text().then(function (text) {
          var detail = "";
          try {
            var payload = JSON.parse(text);
            detail = payload.message || payload.description || "";
          } catch (ignored) {
            detail = "";
          }
          throw apiError(detail || ("HTTP " + response.status), response.status);
        });
      });
  }

  // A genuine API failure must never be rendered as "no forms available".
  // 404 in particular means this server is running code without the feedback
  // API blueprint (a stale process), so give the user an actionable message.
  function apiMessage(error, fallback) {
    var status = error && error.status;
    if (status === 401) {
      return "Your session has expired. Sign in again to view feedback.";
    }
    if (status === 403) {
      return "You do not have permission to view this feedback data.";
    }
    if (status === 404) {
      return "The feedback service is not available on this server. Ask an administrator to restart the application, then try again.";
    }
    if (status >= 500) {
      return "The feedback service is temporarily unavailable. Please try again shortly.";
    }
    if (status === 0 || status == null) {
      return "The server could not be reached. Check your connection and try again.";
    }
    return fallback || "The feedback service returned an unexpected response.";
  }

  function errorPanel(message) {
    var wrap = document.createElement("div");
    wrap.className = "nx-feedback-error";
    wrap.setAttribute("role", "alert");
    var text = document.createElement("p");
    text.textContent = message;
    wrap.appendChild(text);
    return wrap;
  }

  function showError(target, error, fallback) {
    if (!target) {
      return;
    }
    var message = apiMessage(error, fallback);
    target.innerHTML = "";
    target.appendChild(errorPanel(message));
    toast("Feedback unavailable", message, true);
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
    var kind = state === "published" || state === "submitted" || state === "closed"
      ? "success"
      : (state === "draft" || state === "pending" ? "warning" : "info");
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
      cell.textContent = "No live feedback records are available yet.";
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

  function targetLabel(target) {
    var label = (target.subject_code || "") + " · " + (target.subject_name || "");
    if (target.faculty_first || target.faculty_last) {
      label += " · " + (target.faculty_first || "") + " " + (target.faculty_last || "");
    }
    if (target.section) {
      label += " · Section " + target.section;
    }
    return label;
  }

  /* ------------------------------------------------------------------------
     Student — real enrolment targets, live cycles, server-set anonymity
     ------------------------------------------------------------------------ */

  function initStudent() {
    var host = createHost(
      "My feedback forms",
      "Only published cycles targeted to your real enrolments are shown. Submissions are saved in MySQL."
    );
    if (!host) {
      return;
    }
    host.innerHTML =
      '<div data-fb-workflow></div>' +
      '<div data-fb-forms><p>Loading your eligible feedback forms…</p></div>';

    function renderForms(forms) {
      var target = host.querySelector("[data-fb-forms]");
      target.innerHTML = "";
      var flow = host.querySelector("[data-fb-workflow]");
      flow.innerHTML = "";
      flow.appendChild(workflow([
        ["Published cycle", "done"],
        ["Real enrolment checked", "done"],
        ["Submit feedback", forms.length ? "active" : "todo"],
        ["Aggregated reporting", "todo"],
      ]));

      if (!forms.length) {
        target.innerHTML = "<p>No feedback forms are open for your current enrolments. " +
          "A form appears here only when an Administrator publishes a cycle that targets your subject.</p>";
        return;
      }

      forms.forEach(function (form) {
        var card = document.createElement("section");
        card.className = "nx-feedback-form";
        var title = document.createElement("h3");
        title.className = "nx-subheading";
        title.textContent = form.title;
        card.appendChild(title);
        var meta = document.createElement("p");
        meta.className = "nx-hint";
        meta.textContent = (form.semester_label || "") + " · window " +
          String(form.closes_at || "").slice(0, 16).replace("T", " ") +
          " · " + (form.anonymity_mode === "anonymous" ? "anonymous cycle" : "identified cycle");
        card.appendChild(meta);
        if (form.description) {
          var description = document.createElement("p");
          description.textContent = form.description;
          card.appendChild(description);
        }
        card.appendChild(statusBadge("published"));
        var privacy = document.createElement("p");
        privacy.className = "nx-hint";
        privacy.textContent = form.anonymity_mode === "anonymous"
          ? "Anonymous cycle: ratings and comments are not linked to your identity in faculty reports."
          : "Identified cycle: your submission is linked to your student record and visible only to authorized staff.";
        card.appendChild(privacy);

        var formEl = document.createElement("form");
        formEl.className = "nx-feedback-form__body";
        var targetSelect = document.createElement("select");
        targetSelect.setAttribute("data-fb-target", "");
        targetSelect.appendChild(option("", "Select an eligible subject"));
        (form.targets || []).forEach(function (item) {
          var opt = option(item.target_id, targetLabel(item) + (item.already_submitted ? " (already submitted)" : ""));
          if (item.already_submitted) {
            opt.disabled = true;
          }
          targetSelect.appendChild(opt);
        });
        var targetLabelEl = document.createElement("label");
        targetLabelEl.textContent = "Subject and faculty";
        targetLabelEl.appendChild(targetSelect);
        formEl.appendChild(targetLabelEl);

        (form.questions || []).forEach(function (question) {
          var select = document.createElement("select");
          select.setAttribute("data-fb-question", String(question.question_id));
          select.appendChild(option("", "Select a rating"));
          for (var rating = 1; rating <= 5; rating += 1) {
            select.appendChild(option(rating, rating + " / 5"));
          }
          var label = document.createElement("label");
          label.textContent = question.question_text + (question.is_required ? " (required)" : "");
          label.appendChild(select);
          formEl.appendChild(label);
        });

        var comments = document.createElement("textarea");
        comments.rows = 3;
        comments.maxLength = 2000;
        comments.setAttribute("data-fb-comments", "");
        comments.placeholder = "Optional comments";
        var commentLabel = document.createElement("label");
        commentLabel.textContent = "Comments (optional)";
        commentLabel.appendChild(comments);
        formEl.appendChild(commentLabel);

        var consent = document.createElement("input");
        consent.type = "checkbox";
        consent.setAttribute("data-fb-consent", "");
        var consentLabel = document.createElement("label");
        consentLabel.className = "nx-check";
        consentLabel.appendChild(consent);
        consentLabel.appendChild(document.createTextNode(" I confirm this is my own feedback."));
        formEl.appendChild(consentLabel);

        var submit = document.createElement("button");
        submit.type = "submit";
        submit.className = "nx-btn nx-btn--primary";
        submit.textContent = "Submit feedback";
        formEl.appendChild(submit);

        formEl.addEventListener("submit", function (event) {
          event.preventDefault();
          if (!targetSelect.value) {
            toast("Not submitted", "Select an eligible subject first.", true);
            return;
          }
          if (!consent.checked) {
            toast("Not submitted", "Confirm that this is your own feedback.", true);
            return;
          }
          var answers = {};
          var missing = false;
          host.querySelectorAll("[data-fb-question]").forEach(function (node) {
            if (!node.closest(".nx-feedback-form") || node.closest(".nx-feedback-form") !== card) {
              return;
            }
            if (node.value) {
              answers[node.getAttribute("data-fb-question")] = Number(node.value);
            } else {
              missing = true;
            }
          });
          if (missing) {
            toast("Not submitted", "Answer every question in this cycle.", true);
            return;
          }
          postJson("/api/feedback/student/submit", "POST", {
            cycle_id: form.cycle_id,
            target_id: Number(targetSelect.value),
            answers: answers,
            comments: comments.value,
          }).then(function (result) {
            if (result.ok) {
              toast("Feedback submitted", "Your response was saved to MySQL.");
              load();
            } else {
              toast("Not submitted", result.payload.message || result.payload.description || "The server rejected the submission.", true);
            }
          }).catch(function () {
            toast("Not submitted", "The server could not save your feedback.", true);
          });
        });
        card.appendChild(formEl);
        target.appendChild(card);
      });
    }

    function load() {
      getJson("/api/feedback/student/forms")
        .then(function (payload) {
          if (!payload || !Array.isArray(payload.forms)) {
            throw apiError("Unexpected response from the feedback service.", 502);
          }
          renderForms(payload.forms);
        })
        .catch(function (error) {
          // Clear any previously rendered success/empty state before showing
          // the failure, including on a failed realtime refresh.
          host.querySelector("[data-fb-workflow]").innerHTML = "";
          showError(
            host.querySelector("[data-fb-forms]"),
            error,
            "Your feedback forms could not be loaded."
          );
        });
    }

    load();
    if (window.GMURealtime) {
      window.GMURealtime.on(function (event) {
        if (event.event_type && event.event_type.indexOf("feedback.") === 0) {
          load();
        }
      });
    }
  }

  /* ------------------------------------------------------------------------
     Faculty — privacy-safe aggregates only
     ------------------------------------------------------------------------ */

  function initFaculty() {
    var host = createHost(
      "Feedback received",
      "Aggregated ratings for assigned teaching. Individual student identities are never included."
    );
    if (!host) {
      return;
    }
    host.innerHTML =
      '<div data-fb-workflow></div>' +
      '<div data-fb-summary><p>Loading feedback aggregates…</p></div>';

    function load() {
      getJson("/api/feedback/faculty/summary")
        .then(function (payload) {
          var target = host.querySelector("[data-fb-summary]");
          target.innerHTML = "";
          var flow = host.querySelector("[data-fb-workflow]");
          flow.innerHTML = "";
          flow.appendChild(workflow([
            ["Published cycle", "done"],
            ["Responses saved", "done"],
            ["Aggregates only", "active"],
            ["No student identities", "done"],
          ]));
          var privacy = document.createElement("p");
          privacy.className = "nx-hint";
          privacy.textContent = payload.privacy || "";
          target.appendChild(privacy);

          var rows = (payload.aggregates || []).map(function (row) {
            return [
              row.cycle_title,
              row.subject_code + " · " + row.subject_name,
              row.question_text,
              row.responses,
              row.participation,
              row.average_rating,
            ];
          });
          target.appendChild(heading("Rating aggregates"));
          target.appendChild(table(["Cycle", "Subject", "Question", "Responses", "Participants", "Average / 5"], rows));

          var comments = (payload.comments || []).reduce(function (all, row) {
            return all.concat(row.comments || []);
          }, []);
          target.appendChild(heading("Permitted comments"));
          if (!comments.length) {
            var note = document.createElement("p");
            note.className = "nx-hint";
            note.textContent = "No comments are visible under the current cycle privacy settings.";
            target.appendChild(note);
          } else {
            target.appendChild(table(["Comment"], comments.map(function (text) { return [text]; })));
          }
        })
        .catch(function (error) {
          host.querySelector("[data-fb-workflow]").innerHTML = "";
          showError(
            host.querySelector("[data-fb-summary]"),
            error,
            "Feedback aggregates could not be loaded."
          );
        });
    }

    load();
    if (window.GMURealtime) {
      window.GMURealtime.on(function (event) {
        if (event.event_type && event.event_type.indexOf("feedback.") === 0) {
          load();
        }
      });
    }
  }

  /* ------------------------------------------------------------------------
     Admin — cycle configuration, publication, statistics and export
     ------------------------------------------------------------------------ */

  function initAdmin() {
    var host = createHost(
      "Feedback management",
      "Configure cycles from real semesters and subjects; publication and privacy are controlled here."
    );
    if (!host) {
      return;
    }
    host.innerHTML =
      '<div data-fb-workflow></div>' +
      '<section class="nx-feedback-panel" data-fb-create>' +
      '<h3>Create a feedback cycle</h3>' +
      '<div class="nx-form-grid">' +
      '<label>Title<input type="text" data-fb-title maxlength="150" placeholder="Semester 5 course feedback"></label>' +
      '<label>Semester<select data-fb-semester></select></label>' +
      '<label>Opens at<input type="datetime-local" data-fb-opens></label>' +
      '<label>Closes at<input type="datetime-local" data-fb-closes></label>' +
      '<label>Academic period<input type="text" data-fb-period maxlength="80" placeholder="Odd 2026-27"></label>' +
      '<label>Anonymity<select data-fb-anonymity><option value="anonymous">Anonymous</option>' +
      '<option value="identified">Identified</option></select></label>' +
      "</div>" +
      '<label>Description<textarea data-fb-description rows="2" maxlength="4000" placeholder="Optional instructions for students"></textarea></label>' +
      '<label class="nx-check"><input type="checkbox" data-fb-comments-visible> Allow comments to faculty in identified cycles</label>' +
      '<div data-fb-questions></div>' +
      '<div class="nx-actions"><button class="nx-btn nx-btn--secondary" type="button" data-fb-add-question>Add question</button></div>' +
      '<div data-fb-targets></div>' +
      '<div class="nx-actions"><button class="nx-btn nx-btn--secondary" type="button" data-fb-add-target>Add subject target</button>' +
      '<button class="nx-btn nx-btn--primary" type="button" data-fb-create-cycle>Create draft cycle</button></div>' +
      "</section>" +
      '<div data-fb-cycles><p>Loading feedback cycles…</p></div>' +
      '<div class="nx-form-grid"><label>Statistics cycle<select data-fb-cycle-filter></select></label></div>' +
      '<div class="nx-actions"><a class="nx-btn nx-btn--secondary" href="/api/feedback/admin/export.csv" data-fb-export>Export CSV</a></div>' +
      '<div data-fb-stats></div>';

    var state = { options: null };
    var questionsTarget = host.querySelector("[data-fb-questions]");
    var targetsTarget = host.querySelector("[data-fb-targets]");

    function addQuestion() {
      var row = document.createElement("div");
      row.className = "nx-form-grid nx-feedback-row";
      var text = document.createElement("input");
      text.type = "text";
      text.maxLength = 300;
      text.setAttribute("data-fb-question-text", "");
      text.placeholder = "Question text";
      var label = document.createElement("label");
      label.textContent = "Question";
      label.appendChild(text);
      var required = document.createElement("input");
      required.type = "checkbox";
      required.checked = true;
      required.setAttribute("data-fb-question-required", "");
      var requiredLabel = document.createElement("label");
      requiredLabel.className = "nx-check";
      requiredLabel.appendChild(required);
      requiredLabel.appendChild(document.createTextNode(" Required"));
      var remove = document.createElement("button");
      remove.type = "button";
      remove.className = "nx-btn nx-btn--ghost nx-btn--sm";
      remove.textContent = "Remove";
      remove.addEventListener("click", function () { row.remove(); });
      row.appendChild(label);
      row.appendChild(requiredLabel);
      row.appendChild(remove);
      questionsTarget.appendChild(row);
    }

    function selectedSemester() {
      var options = state.options || {};
      var value = host.querySelector("[data-fb-semester]").value;
      return Array.prototype.find.call(options.semesters || [], function (item) {
        return String(item.semester_id) === String(value);
      }) || null;
    }

    function subjectsForSelectedSemester() {
      var options = state.options || {};
      var semester = selectedSemester();
      if (!semester) { return options.subjects || []; }
      return (options.subjects || []).filter(function (item) {
        return Number(item.course_id) === Number(semester.course_id)
          && Number(item.semester_number) === Number(semester.semester_number);
      });
    }

    function addTarget() {
      var options = state.options || {};
      var subjects = subjectsForSelectedSemester();
      var row = document.createElement("div");
      row.className = "nx-form-grid nx-feedback-row";
      var subject = document.createElement("select");
      subject.setAttribute("data-fb-subject", "");
      fillSelect(subject, subjects, "subject_name", "subject_id", "Select subject");
      subjects.forEach(function (item) {
        var opt = Array.prototype.find.call(subject.options, function (node) {
          return node.value === String(item.subject_id);
        });
        if (opt) { opt.textContent = item.subject_code + " · " + item.subject_name; }
      });
      var subjectLabel = document.createElement("label");
      subjectLabel.textContent = "Subject";
      subjectLabel.appendChild(subject);

      var faculty = document.createElement("select");
      faculty.setAttribute("data-fb-faculty", "");
      fillSelect(
        faculty,
        (options.faculty || []).map(function (item) {
          return {
            faculty_id: item.faculty_id,
            label: (item.first_name || "") + " " + (item.last_name || "") + " · " + item.employee_id,
          };
        }),
        "label",
        "faculty_id",
        "Any assigned faculty"
      );
      var facultyLabel = document.createElement("label");
      facultyLabel.textContent = "Faculty";
      facultyLabel.appendChild(faculty);

      var section = document.createElement("select");
      section.setAttribute("data-fb-section", "");
      fillSelect(section, options.sections || [], "section", "section", "Any section");
      var sectionLabel = document.createElement("label");
      sectionLabel.textContent = "Section";
      sectionLabel.appendChild(section);

      var remove = document.createElement("button");
      remove.type = "button";
      remove.className = "nx-btn nx-btn--ghost nx-btn--sm";
      remove.textContent = "Remove";
      remove.addEventListener("click", function () { row.remove(); });
      row.setAttribute("data-fb-target-row", "");
      row.appendChild(subjectLabel);
      row.appendChild(facultyLabel);
      row.appendChild(sectionLabel);
      row.appendChild(remove);
      targetsTarget.appendChild(row);
    }

    function createCycle() {
      var questions = Array.prototype.map.call(
        questionsTarget.querySelectorAll("[data-fb-question-text]"),
        function (input, index) {
          var row = input.closest(".nx-feedback-row");
          var required = row ? row.querySelector("[data-fb-question-required]") : null;
          return {
            question_text: input.value.trim(),
            sort_order: index + 1,
            is_required: required ? required.checked : true,
          };
        }
      ).filter(function (question) { return !!question.question_text; });

      var targets = Array.prototype.map.call(
        targetsTarget.querySelectorAll("[data-fb-target-row]"),
        function (row) {
          return {
            subject_id: row.querySelector("select[data-fb-subject]") ? Number(row.querySelector("select[data-fb-subject]").value) : null,
            faculty_id: row.querySelector("select[data-fb-faculty]") ? row.querySelector("select[data-fb-faculty]").value : null,
            section: row.querySelector("select[data-fb-section]") ? row.querySelector("select[data-fb-section]").value : null,
          };
        }
      );

      var body = {
        title: host.querySelector("[data-fb-title]").value.trim(),
        semester_id: Number(host.querySelector("[data-fb-semester]").value),
        opens_at: host.querySelector("[data-fb-opens]").value,
        closes_at: host.querySelector("[data-fb-closes]").value,
        academic_period: host.querySelector("[data-fb-period]").value,
        description: host.querySelector("[data-fb-description]").value,
        anonymity_mode: host.querySelector("[data-fb-anonymity]").value,
        comments_visible_to_faculty: host.querySelector("[data-fb-comments-visible]").checked,
        questions: questions,
        targets: targets,
      };
      if (!body.title || !body.semester_id || !body.opens_at || !body.closes_at) {
        toast("Cycle not created", "Title, semester and both dates are required.", true);
        return;
      }
      if (!questions.length || !targets.length || targets.some(function (item) { return !item.subject_id; })) {
        toast("Cycle not created", "Add at least one question and one subject target.", true);
        return;
      }
      var selected = selectedSemester();
      var allSubjects = (state.options || {}).subjects || [];
      var mismatched = selected && targets.some(function (item) {
        var subject = Array.prototype.find.call(allSubjects, function (candidate) {
          return Number(candidate.subject_id) === Number(item.subject_id);
        });
        return !subject
          || Number(subject.course_id) !== Number(selected.course_id)
          || Number(subject.semester_number) !== Number(selected.semester_number);
      });
      if (mismatched) {
        toast("Cycle not created", "Every subject target must belong to the selected semester and course.", true);
        return;
      }
      postJson("/api/feedback/admin/cycles", "POST", body)
        .then(function (result) {
          if (result.ok) {
            toast("Draft cycle created", "Publish it when the submission window is ready.");
            host.querySelector("[data-fb-title]").value = "";
            loadCycles();
          } else {
            toast("Cycle not created", result.payload.message || result.payload.description || "The server rejected the cycle.", true);
          }
        })
        .catch(function () {
          toast("Cycle not created", "The server could not save the cycle.", true);
        });
    }

    function changeStatus(id, status) {
      if (!window.confirm((status === "publish" ? "Publish" : "Close") + " this feedback cycle?")) {
        return;
      }
      postJson("/api/feedback/admin/cycles/" + id + "/" + status, "POST", {})
        .then(function (result) {
          if (result.ok) {
            toast("Cycle updated", "The status change was saved to MySQL.");
            loadCycles();
          } else {
            toast("Cycle not updated", result.payload.message || result.payload.description || "The server rejected the change.", true);
          }
        })
        .catch(function () {
          toast("Cycle not updated", "The server could not change the cycle.", true);
        });
    }

    function renderCycles(cycles) {
      var target = host.querySelector("[data-fb-cycles]");
      target.innerHTML = "";
      target.appendChild(heading("Feedback cycles"));
      var rows = (cycles || []).map(function (cycle) {
        var actions = document.createElement("div");
        actions.className = "nx-cluster";
        if (cycle.status === "draft") {
          var publish = document.createElement("button");
          publish.type = "button";
          publish.className = "nx-btn nx-btn--primary nx-btn--sm";
          publish.textContent = "Publish";
          publish.addEventListener("click", function () { changeStatus(cycle.cycle_id, "publish"); });
          actions.appendChild(publish);
        }
        if (cycle.status === "published") {
          var close = document.createElement("button");
          close.type = "button";
          close.className = "nx-btn nx-btn--secondary nx-btn--sm";
          close.textContent = "Close";
          close.addEventListener("click", function () { changeStatus(cycle.cycle_id, "close"); });
          actions.appendChild(close);
        }
        return [
          cycle.title,
          cycle.semester_number + " · " + cycle.term_label + " · " + cycle.year_label,
          String(cycle.opens_at).slice(0, 16).replace("T", " "),
          cycle.question_count,
          cycle.target_count,
          cycle.response_count,
          cycle.anonymity_mode,
          statusBadge(cycle.status),
          actions,
        ];
      });
      target.appendChild(table(
        ["Cycle", "Semester", "Opens", "Questions", "Targets", "Responses", "Anonymity", "Status", "Action"],
        rows
      ));
      var savedTargets = [];
      (cycles || []).forEach(function (cycle) {
        (cycle.targets || []).forEach(function (item) {
          savedTargets.push([
            cycle.title,
            (item.subject_code || ("Subject " + item.subject_id)) +
              (item.subject_name ? " · " + item.subject_name : ""),
            item.section || "Any section",
            item.faculty_first ? (item.faculty_first + " " + item.faculty_last) : "Any assigned faculty",
          ]);
        });
      });
      target.appendChild(heading("Saved cycle targets"));
      target.appendChild(table(["Cycle", "Subject", "Section", "Faculty"], savedTargets));
    }

    function loadSummary(cycleId) {
      getJson("/api/feedback/admin/summary" + (cycleId ? "?cycle_id=" + encodeURIComponent(cycleId) : ""))
        .then(function (payload) {
          host.querySelector("[data-fb-export]").href =
            "/api/feedback/admin/export.csv" + (cycleId ? "?cycle_id=" + encodeURIComponent(cycleId) : "");
          var target = host.querySelector("[data-fb-stats]");
          target.innerHTML = "";
          var responses = (payload.aggregates || []).reduce(function (sum, row) { return sum + Number(row.responses || 0); }, 0);
          var cells = [
            ["Response items", responses],
            ["Question groups", (payload.aggregates || []).length],
            ["Identified comment groups", (payload.identified_comments || []).length],
          ];
          var html = '<div class="nx-stat-grid">';
          cells.forEach(function (cell) {
            html += '<div class="nx-stat"><span>' + cell[0] + "</span><strong>" + cell[1] + "</strong></div>";
          });
          html += "</div>";
          target.innerHTML = html;
          var rows = (payload.aggregates || []).map(function (row) {
            return [
              row.cycle_title,
              row.subject_code + " · " + row.subject_name,
              row.question_text,
              row.responses,
              row.participation,
              row.average_rating,
            ];
          });
          target.appendChild(table(["Cycle", "Subject", "Question", "Responses", "Participants", "Average / 5"], rows));
          target.appendChild(heading("Identified-cycle comments"));
          var comments = (payload.identified_comments || []).reduce(function (all, row) {
            return all.concat(row.comments || []);
          }, []);
          target.appendChild(table(["Comment"], comments.map(function (text) { return [text]; })));
        })
        .catch(function (error) {
          showError(
            host.querySelector("[data-fb-stats]"),
            error,
            "Feedback statistics could not be loaded."
          );
        });
    }

    function loadCycles() {
      getJson("/api/feedback/admin/cycles")
        .then(function (payload) {
          var cycles = payload.cycles || [];
          renderCycles(cycles);
          var filter = host.querySelector("[data-fb-cycle-filter]");
          var previous = filter.value;
          fillSelect(filter, cycles, "title", "cycle_id", "All cycles");
          if (previous) { filter.value = previous; }
          var flow = host.querySelector("[data-fb-workflow]");
          flow.innerHTML = "";
          flow.appendChild(workflow([
            ["Configure targets and questions", cycles.length ? "done" : "active"],
            ["Publish the window", cycles.some(function (c) { return c.status !== "draft"; }) ? "done" : "active"],
            ["Students submit", "active"],
            ["Analyze and export", "todo"],
          ]));
          loadSummary(filter.value);
        })
        .catch(function (error) {
          showError(
            host.querySelector("[data-fb-cycles]"),
            error,
            "Feedback cycles could not be loaded."
          );
        });
    }

    getJson("/api/feedback/admin/options")
      .then(function (options) {
        state.options = options;
        fillSelect(host.querySelector("[data-fb-semester]"), options.semesters || [], null, "semester_id", "Select semester");
        (options.semesters || []).forEach(function (semester) {
          var opt = Array.prototype.find.call(host.querySelector("[data-fb-semester]").options, function (node) {
            return node.value === String(semester.semester_id);
          });
          if (opt) {
            opt.textContent = "Semester " + semester.semester_number + " · " + semester.term_label + " · " + semester.year_label;
          }
        });
        addQuestion();
        addTarget();
        loadCycles();
      })
      .catch(function (error) {
        showError(
          host.querySelector("[data-fb-cycles]"),
          error,
          "Live cycle options could not be loaded."
        );
      });

    host.querySelector("[data-fb-add-question]").addEventListener("click", addQuestion);
    host.querySelector("[data-fb-add-target]").addEventListener("click", addTarget);
    host.querySelector("[data-fb-create-cycle]").addEventListener("click", createCycle);
    host.querySelector("[data-fb-cycle-filter]").addEventListener("change", function () {
      loadSummary(this.value);
    });

    if (window.GMURealtime) {
      window.GMURealtime.on(function (event) {
        if (event.event_type && event.event_type.indexOf("feedback.") === 0) {
          loadCycles();
        }
      });
    }
  }

  function boot() {
    if (role === "student") { initStudent(); }
    else if (role === "faculty") { initFaculty(); }
    else if (role === "admin") { initAdmin(); }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();

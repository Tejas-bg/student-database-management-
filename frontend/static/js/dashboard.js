/* ==========================================================================
   GM University Management System — Dashboard interaction layer (interface)

   Frontend-only behaviour for the demonstration workspaces:

     - live table search and chip filters
     - client-side pagination of rows
     - header search that filters the current page's tables
     - demo form submissions that never send data anywhere
     - a "/" shortcut to focus search

   No fetch(), WebSocket, credential handling, or database call exists in this
   file. Every row it filters is static sample markup authored in the HTML.
   ========================================================================== */

(function () {
  "use strict";

  function ready(fn) {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", fn);
    } else {
      fn();
    }
  }

  function notify(title, message) {
    if (window.GMU && typeof window.GMU.toast === "function") {
      window.GMU.toast(title, message);
    }
  }

  /* ------------------------------------------------------------------------
     Tables
     ------------------------------------------------------------------------ */

  function initTables() {
    var headerSearch = document.querySelector("[data-dashboard-search] input");
    var renderers = [];

    document.querySelectorAll("[data-table-section]").forEach(function (section) {
      var table = section.querySelector("[data-demo-table]");
      if (!table || !table.tBodies.length) {
        return;
      }

      var rows = Array.prototype.slice.call(table.tBodies[0].rows);
      var pageSize = parseInt(table.getAttribute("data-page-size"), 10) || 10;
      var localSearch = section.querySelector("[data-table-search]");
      var info = section.querySelector("[data-page-info]");
      var prev = section.querySelector("[data-page-prev]");
      var next = section.querySelector("[data-page-next]");
      var chips = Array.prototype.slice.call(section.querySelectorAll("[data-filter]"));
      var state = { page: 1, filters: {} };

      function terms() {
        var list = [];
        if (localSearch && localSearch.value.trim()) {
          list.push(localSearch.value.trim().toLowerCase());
        }
        if (headerSearch && headerSearch.value.trim()) {
          list.push(headerSearch.value.trim().toLowerCase());
        }
        return list;
      }

      function matches(row) {
        var text = row.textContent.toLowerCase();
        var queries = terms();
        if (
          queries.some(function (q) {
            return text.indexOf(q) === -1;
          })
        ) {
          return false;
        }

        return Object.keys(state.filters).every(function (key) {
          var wanted = state.filters[key];
          if (!wanted) {
            return true;
          }
          var actual = (row.getAttribute("data-" + key) || "").toLowerCase();
          return actual.indexOf(wanted.toLowerCase()) !== -1;
        });
      }

      function render() {
        var visible = rows.filter(matches);
        var pages = Math.max(1, Math.ceil(visible.length / pageSize));
        if (state.page > pages) {
          state.page = pages;
        }

        var start = (state.page - 1) * pageSize;
        var end = Math.min(start + pageSize, visible.length);

        rows.forEach(function (row) {
          row.hidden = true;
        });
        visible.slice(start, end).forEach(function (row) {
          row.hidden = false;
        });

        if (info) {
          info.textContent = visible.length
            ? "Showing " + (start + 1) + "–" + end + " of " + visible.length + " records"
            : "No records match these filters";
        }
        if (prev) {
          prev.disabled = state.page <= 1;
        }
        if (next) {
          next.disabled = state.page >= pages;
        }

        var empty = section.querySelector("[data-table-empty]");
        if (empty) {
          empty.hidden = visible.length !== 0;
        }
      }

      if (localSearch) {
        localSearch.addEventListener("input", function () {
          state.page = 1;
          render();
        });
      }

      chips.forEach(function (chip) {
        chip.addEventListener("click", function () {
          var key = chip.getAttribute("data-filter");
          var value = chip.getAttribute("data-value") || "";

          chips
            .filter(function (item) {
              return item.getAttribute("data-filter") === key;
            })
            .forEach(function (item) {
              var active = item === chip;
              item.classList.toggle("is-active", active);
              item.setAttribute("aria-pressed", active ? "true" : "false");
            });

          state.filters[key] = value;
          state.page = 1;
          render();
        });
      });

      if (prev) {
        prev.addEventListener("click", function () {
          state.page = Math.max(1, state.page - 1);
          render();
        });
      }
      if (next) {
        next.addEventListener("click", function () {
          state.page += 1;
          render();
        });
      }

      render();
      renderers.push(function () {
        state.page = 1;
        render();
      });
    });

    if (headerSearch) {
      headerSearch.addEventListener("input", function () {
        renderers.forEach(function (render) {
          render();
        });
      });
    }
  }

  /* ------------------------------------------------------------------------
     Filterable lists (notifications, feedback queues)
     ------------------------------------------------------------------------ */

  function initLists() {
    document.querySelectorAll("[data-filter-list]").forEach(function (root) {
      var chips = Array.prototype.slice.call(root.querySelectorAll("[data-list-filter]"));
      var items = Array.prototype.slice.call(root.querySelectorAll("[data-list-item]"));
      var empty = root.querySelector("[data-list-empty]");

      function render() {
        var active = chips.filter(function (chip) {
          return chip.classList.contains("is-active");
        });

        var visible = items.filter(function (item) {
          return active.every(function (chip) {
            var key = chip.getAttribute("data-list-filter");
            var value = chip.getAttribute("data-value") || "";
            if (!value) {
              return true;
            }
            return (item.getAttribute("data-" + key) || "").toLowerCase() === value.toLowerCase();
          });
        });

        items.forEach(function (item) {
          item.hidden = true;
        });
        visible.forEach(function (item) {
          item.hidden = false;
        });

        if (empty) {
          empty.hidden = visible.length !== 0;
        }
      }

      chips.forEach(function (chip) {
        chip.addEventListener("click", function () {
          var key = chip.getAttribute("data-list-filter");
          chips.forEach(function (item) {
            if (item.getAttribute("data-list-filter") === key) {
              var active = item === chip;
              item.classList.toggle("is-active", active);
              item.setAttribute("aria-pressed", active ? "true" : "false");
            }
          });
          render();
        });
      });

      render();
    });
  }

  /* ------------------------------------------------------------------------
     Mark all notifications on a page as read (visual only)
     ------------------------------------------------------------------------ */

  function initMarkRead() {
    document.querySelectorAll("[data-mark-page-read]").forEach(function (button) {
      button.addEventListener("click", function () {
        document.querySelectorAll("[data-list-item]").forEach(function (item) {
          if (item.getAttribute("data-status") === "unread") {
            item.setAttribute("data-status", "read");
            var dot = item.querySelector("[data-unread-dot]");
            if (dot) {
              dot.remove();
            }
          }
        });

        document.querySelectorAll("[data-filter-list]").forEach(function (root) {
          var all = root.querySelector('[data-list-filter="status"][data-value=""]');
          if (all) {
            all.click();
          }
        });

        var summary = document.querySelector("[data-unread-summary]");
        if (summary) {
          summary.textContent = "0 unread";
        }

        notify("Notifications marked read", "This only changes the interface. Nothing was stored or sent.");
      });
    });
  }

  /* ------------------------------------------------------------------------
     Forms — present, keyboard accessible, and intentionally inert.
     ------------------------------------------------------------------------ */

  function initForms() {
    document.querySelectorAll("[data-demo-form]").forEach(function (form) {
      form.addEventListener("submit", function (event) {
        event.preventDefault();
        var message =
          form.getAttribute("data-demo-message") ||
          "This form is an interface preview. Nothing was validated, stored, or sent to a server.";
        notify("Action not saved", message);
      });
    });
  }

  /* ------------------------------------------------------------------------
     Feedback page wiring — courses from enrolment, faculty from assignment
     ------------------------------------------------------------------------ */

  function initFeedbackPage() {
    // Feedback pages are served by feedback.js against the live cycle APIs.
    // The legacy single-rating form wiring must not post to /feedback here.
    if (document.body.getAttribute("data-page") === "feedback") {
      return;
    }
    var form = document.querySelector("#fb-form");
    var courseSelect = document.querySelector("#fb-course");
    var facultySelect = document.querySelector("#fb-faculty");
    var termSelect = document.querySelector("#fb-term");
    var hint = document.querySelector("#fb-faculty-hint");
    if (!form || !courseSelect) {
      return;
    }

    function loadCourses() {
      fetch("/feedback/courses", { credentials: "same-origin" })
        .then(function (response) { return response.ok ? response.json() : Promise.reject(new Error("courses")); })
        .then(function (payload) {
          var courses = (payload && payload.courses) || [];
          courseSelect.innerHTML = '<option value="">Select a course</option>';
          courses.forEach(function (course) {
            var option = document.createElement("option");
            option.value = String(course.subject_id);
            option.textContent = ((course.subject_code || "") + " - " + (course.subject_name || "")).trim() + " (Semester " + (course.semester_number || "") + ")";
            courseSelect.appendChild(option);
            if (!window.FEEDBACK_COURSES) {
              window.FEEDBACK_COURSES = {};
            }
            window.FEEDBACK_COURSES[String(course.subject_id)] = { semester_id: course.semester_id, subject_name: course.subject_name };
            if (termSelect) {
              var termOption = document.createElement("option");
              termOption.value = String(course.semester_id);
              termOption.textContent = "Semester " + (course.semester_number || "");
              termSelect.appendChild(termOption);
            }
          });
        })
        .catch(function () { /* keep the placeholder option */ });
    }

    function loadFaculty(subjectId, semesterId) {
      if (!subjectId || !semesterId) {
        if (facultySelect) { facultySelect.disabled = true; }
        if (hint) { hint.hidden = false; }
        return;
      }
      fetch("/feedback/faculty?subject_id=" + encodeURIComponent(String(subjectId)) + "&semester_id=" + encodeURIComponent(String(semesterId)), { credentials: "same-origin" })
        .then(function (response) { return response.ok ? response.json() : Promise.reject(new Error("faculty")); })
        .then(function (payload) {
          var faculty = (payload && payload.faculty) || [];
          facultySelect.innerHTML = '<option value="">Select faculty</option>';
          faculty.forEach(function (member) {
            var option = document.createElement("option");
            option.value = String(member.faculty_id);
            option.textContent = ((member.first_name || "") + " " + (member.last_name || "")).trim() + " - " + (member.designation || "");
            facultySelect.appendChild(option);
          });
          if (facultySelect) { facultySelect.disabled = faculty.length === 0; }
          if (hint) { hint.hidden = faculty.length > 0; }
        })
        .catch(function () { /* keep the placeholder option */ });
    }

    if (facultySelect && termSelect) {
      courseSelect.addEventListener("change", function () {
        var courseId = courseSelect.value ? parseInt(courseSelect.value, 10) : null;
        var course = courseId ? (window.FEEDBACK_COURSES || {})[String(courseId)] : null;
        loadFaculty(courseId, course ? course.semester_id : null);
        if (termSelect) { termSelect.disabled = !courseId; }
      });
      loadCourses();
    }
  }

  /* ------------------------------------------------------------------------
     Feedback submission — validated, then persisted through the API
     ------------------------------------------------------------------------ */

  function submitFeedback(form) {
    var courseSelect = form.querySelector("#fb-course");
    var facultySelect = form.querySelector("#fb-faculty");
    var termSelect = form.querySelector("#fb-term");
    var ratingInput = null;
    Array.prototype.forEach.call(form.querySelectorAll('input[name="rating"]'), function (input) {
      if (input.checked) {
        ratingInput = input;
      }
    });
    var comment = form.querySelector("#fb-comment");
    var consent = form.querySelector('input[name="consent"]');

    var courseId = courseSelect ? parseInt(courseSelect.value, 10) : null;
    var facultyId = facultySelect ? parseInt(facultySelect.value, 10) : null;
    var semesterId = termSelect ? parseInt(termSelect.value, 10) : null;
    if (!semesterId && courseId && window.FEEDBACK_COURSES) {
      var selectedCourse = window.FEEDBACK_COURSES[String(courseId)];
      semesterId = selectedCourse ? selectedCourse.semester_id : null;
    }
    var rating = ratingInput ? parseInt(ratingInput.value, 10) : null;
    var comments = comment ? (comment.value || "").trim() : "";

    if (!courseId) {
      notify("Feedback not submitted", "Please choose a course first.");
      return;
    }
    if (!facultyId) {
      notify("Feedback not submitted", "Please choose a faculty member for the course.");
      return;
    }
    if (!rating) {
      notify("Feedback not submitted", "Please choose an overall rating.");
      return;
    }
    if (consent && !consent.checked) {
      notify("Feedback not submitted", "Please accept the consent statement to submit.");
      return;
    }

    fetch("/csrf-token", { credentials: "same-origin" })
      .then(function (response) { return response.ok ? response.json() : Promise.reject(new Error("csrf")); })
      .then(function (payload) {
        return fetch("/feedback", {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": payload.csrf_token,
          },
          body: JSON.stringify({
            subject_id: courseId,
            faculty_id: facultyId,
            semester_id: semesterId,
            rating: rating,
            comments: comments,
            is_anonymous: false,
          }),
        }).then(function (response) {
          return response.json().then(function (body) { return { ok: response.ok, body: body }; });
        });
      })
      .then(function (result) {
        if (result.ok) {
          notify("Feedback submitted", "Thank you. Your course feedback was recorded.");
          form.reset();
        } else {
          notify("Feedback could not be submitted", (result.body && result.body.message) || "Please try again.");
        }
      })
      .catch(function () {
        notify("Feedback could not be submitted", "Please try again.");
      });
  }

  function initFeedbackForms() {
    if (document.body.getAttribute("data-page") === "feedback") {
      return;
    }
    document.querySelectorAll("[data-feedback-form]").forEach(function (form) {
      form.addEventListener("submit", function (event) {
        event.preventDefault();
        submitFeedback(form);
      });
    });
  }

  /* ------------------------------------------------------------------------
     Search shortcut
     ------------------------------------------------------------------------ */

  function initShortcut() {
    var input = document.querySelector("[data-dashboard-search] input");
    if (!input) {
      return;
    }

    document.addEventListener("keydown", function (event) {
      var tag = (document.activeElement && document.activeElement.tagName) || "";
      var typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
      if (event.key === "/" && !typing) {
        event.preventDefault();
        input.focus();
      }
    });
  }

  /* ------------------------------------------------------------------------
     Boot
     ------------------------------------------------------------------------ */

  ready(function () {
    initTables();
    initLists();
    initMarkRead();
    initForms();
    initFeedbackForms();
    initFeedbackPage();
    initShortcut();
  });
})();

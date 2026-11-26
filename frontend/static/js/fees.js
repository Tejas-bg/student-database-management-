/* ==========================================================================
   Fees and Payments workspaces

   Socket.IO is used ONLY to show a refresh notice. Every record displayed here
   is fetched from the server over an authenticated HTTP request, and no amount,
   balance, name or personal value is ever rendered from a broadcast payload.
   Manual payments are recorded as pending and verified separately by an admin.
   ========================================================================== */

(function () {
  "use strict";

  var page = document.body.getAttribute("data-fee-page") || "";
  var csrf = window.GMU_FEE_Csrf || "";
  var selectedPaymentId = null;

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
          if (Array.isArray(data.errors)) { message += ": " + data.errors.join(" "); }
          throw new Error(message);
        }
        return data;
      });
    });
  }

  function money(value) {
    return "₹" + Number(value || 0).toLocaleString("en-IN", {
      minimumFractionDigits: 2, maximumFractionDigits: 2,
    });
  }

  function setText(selector, value) {
    var node = document.querySelector(selector);
    if (node) { node.textContent = value; }
  }

  function message(error) {
    setText("[data-fee-status-text]", error && error.message ? error.message : String(error));
    if (window.console && console.error) { console.error(error); }
  }

  function row(values) {
    var tr = document.createElement("tr");
    values.forEach(function (value) {
      var td = document.createElement("td");
      if (value === null || value === undefined || value === "") {
        td.textContent = "—";
      } else if (value instanceof Node) {
        td.appendChild(value);
      } else {
        td.textContent = String(value);
      }
      tr.appendChild(td);
    });
    return tr;
  }

  function button(label, onClick, className) {
    var node = document.createElement("button");
    node.type = "button";
    node.className = className || "nx-btn nx-btn--ghost nx-btn--sm";
    node.textContent = label;
    node.addEventListener("click", onClick);
    return node;
  }

  function fill(target, rows, columns, emptyMessage) {
    var body = document.querySelector(target);
    if (!body) { return; }
    body.textContent = "";
    if (!rows || !rows.length) {
      body.appendChild(row([emptyMessage]));
      return;
    }
    rows.forEach(function (item) { body.appendChild(item); });
  }

  function filterQuery() {
    var parts = [];
    document.querySelectorAll("[data-fee-filter]").forEach(function (node) {
      if (node.value) {
        parts.push(encodeURIComponent(node.getAttribute("data-fee-filter")) + "=" + encodeURIComponent(node.value));
      }
    });
    return parts.length ? "?" + parts.join("&") : "";
  }

  function addOptions(select, items, valueKey, labelFn) {
    if (!select) { return; }
    var current = select.value;
    while (select.options.length > 1) { select.remove(1); }
    (items || []).forEach(function (item) {
      var option = document.createElement("option");
      option.value = String(item[valueKey]);
      option.textContent = labelFn(item);
      select.appendChild(option);
    });
    select.value = current;
  }

  function loadOptions() {
    return api("/api/fees/options").then(function (data) {
      addOptions(document.querySelector('[data-fee-filter="department_id"]'),
        data.departments, "department_id", function (item) {
          return item.department_code + " · " + item.department_name;
        });
      addOptions(document.querySelector('[data-fee-filter="course_id"]'),
        data.courses, "course_id", function (item) {
          return item.course_code + " · " + item.course_name;
        });
      addOptions(document.querySelector('[data-fee-filter="academic_year_id"]'),
        data.academic_years, "academic_year_id", function (item) { return item.year_label; });
      var semesters = [];
      (data.semesters || []).forEach(function (item) {
        if (semesters.indexOf(item.semester_number) === -1) { semesters.push(item.semester_number); }
      });
      semesters.sort(function (a, b) { return a - b; });
      addOptions(document.querySelector('[data-fee-filter="semester_number"]'),
        semesters.map(function (value) { return { semester_number: value }; }),
        "semester_number", function (item) { return "Semester " + item.semester_number; });
      addOptions(document.querySelector('[data-fee-filter="student_id"]'),
        data.students, "student_id", function (item) {
          return item.usn + " · " + item.first_name + " " + item.last_name;
        });
    });
  }

  // -------------------------------------------------------------------------
  // Admin workspace
  // -------------------------------------------------------------------------

  function loadStructures() {
    return api("/api/fees/structures" + filterQuery()).then(function (data) {
      fill("[data-fee-structure-rows]", (data.structures || []).map(function (item) {
        var use = button("Use for payment", function () {
          var field = document.getElementById("pay-structure");
          if (field) { field.value = item.fee_structure_id; }
        });
        return row([
          item.fee_head, item.course_code, item.year_label, item.semester_number,
          money(item.amount), item.due_date || "—", item.assigned_students,
          item.payment_count, use,
        ]);
      }), "No fee structures found for these filters.");
    });
  }

  function loadPreview() {
    return api("/api/fees/assignments/preview" + filterQuery()).then(function (data) {
      var studentBox = document.querySelector("[data-fee-preview-students]");
      var structureBox = document.querySelector("[data-fee-preview-structures]");
      if (studentBox) {
        studentBox.textContent = "";
        (data.students || []).forEach(function (item) {
          var label = document.createElement("label");
          var check = document.createElement("input");
          check.type = "checkbox";
          check.name = "student_ids";
          check.value = item.student_id;
          label.appendChild(check);
          label.appendChild(document.createTextNode(" " + item.usn + " · sem " + item.current_semester));
          studentBox.appendChild(label);
        });
        if (!(data.students || []).length) { studentBox.textContent = "No active students match."; }
      }
      if (structureBox) {
        structureBox.textContent = "";
        (data.structures || []).forEach(function (item) {
          var label = document.createElement("label");
          var check = document.createElement("input");
          check.type = "checkbox";
          check.name = "structure_ids";
          check.value = item.fee_structure_id;
          label.appendChild(check);
          label.appendChild(document.createTextNode(" " + item.course_code + " · " + item.fee_head + " · sem " + item.semester_number));
          structureBox.appendChild(label);
        });
        if (!(data.structures || []).length) { structureBox.textContent = "No fee structures match."; }
      }
    });
  }

  function loadAssignments() {
    return api("/api/fees/assignments" + filterQuery()).then(function (data) {
      fill("[data-fee-assignment-rows]", (data.assignments || []).map(function (item) {
        return row([
          item.usn, item.fee_head, item.course_code, item.semester_number,
          item.assignment_rule, item.assigned_at,
        ]);
      }), "No active fee assignments found.");
    });
  }

  function loadOverview() {
    return api("/api/fees/overview" + filterQuery()).then(function (data) {
      var totals = data.totals || {};
      setText("[data-fee-totals]",
        "Payable " + money(totals.total_payable) + " · Paid " + money(totals.total_paid) +
        " · Outstanding " + money(totals.outstanding) +
        " · Paid " + totals.paid + ", Partial " + totals.partial +
        ", Pending " + totals.pending + ", Overdue " + totals.overdue);
      fill("[data-fee-overview-rows]", (data.rows || []).map(function (item) {
        return row([
          item.usn, item.first_name + " " + item.last_name, item.department_code,
          item.course_code, item.current_semester, money(item.total_payable),
          money(item.total_paid), money(item.outstanding), item.status,
        ]);
      }), "No students match these filters.");
    });
  }

  function openDetail(paymentId) {
    selectedPaymentId = paymentId;
    return api("/api/fees/payments/" + paymentId + "/detail").then(function (data) {
      var target = document.querySelector("[data-fee-detail-content]");
      if (!target) { return; }
      target.textContent = "";
      var p = data.payment || {};
      target.appendChild(row([
        "Payment #" + p.payment_id, p.usn, p.fee_head, p.payment_date,
        money(p.amount_paid), p.payment_mode, p.payment_status,
        p.receipt_no || "No receipt (not verified)",
      ]));
      (data.corrections || []).forEach(function (item) {
        target.appendChild(row([
          "Correction #" + item.correction_id, item.correction_type,
          item.reason, item.created_at,
        ]));
      });
      var amount = document.getElementById("corr-amount");
      if (amount) { amount.value = p.amount_paid; }
      var date = document.getElementById("corr-date");
      if (date) { date.value = p.payment_date; }
      var mode = document.getElementById("corr-mode");
      if (mode) { mode.value = p.payment_mode; }
      var status = document.getElementById("corr-status");
      if (status) { status.value = p.payment_status; }
      var reference = document.getElementById("corr-ref");
      if (reference) { reference.value = p.transaction_ref || ""; }
      var remarks = document.getElementById("corr-remarks");
      if (remarks) { remarks.value = p.remarks || ""; }
      var panel = document.querySelector("[data-fee-detail]");
      if (panel) { panel.hidden = false; }
      var verifyForm = document.querySelector("[data-fee-verify-form]");
      if (verifyForm) { verifyForm.hidden = p.payment_status !== "pending"; }
    });
  }

  function loadPayments() {
    return api("/api/fees/payments" + filterQuery()).then(function (data) {
      fill("[data-fee-payment-rows]", (data.payments || []).map(function (item) {
        var receipt = "—";
        if (item.receipt_no && item.payment_status === "success") {
          var link = document.createElement("a");
          link.href = "/fees/receipt/" + item.payment_id + "/";
          link.textContent = item.receipt_no;
          receipt = link;
        }
        return row([
          receipt, item.usn, item.fee_head, item.payment_date, money(item.amount_paid),
          item.payment_mode, item.payment_status,
          button("Detail", function () { openDetail(item.payment_id).catch(message); }),
        ]);
      }), "No payment records match these filters.");
    });
  }

  function loadAdmin() {
    loadStructures().then(loadPreview).then(loadAssignments).then(loadOverview)
      .then(loadPayments).then(function () {
        setText("[data-fee-status-text]", "Fee records loaded from MySQL. Manual recording only — no gateway.");
      }).catch(message);
  }

  function formObject(form) {
    var data = {};
    new FormData(form).forEach(function (value, key) { data[key] = value; });
    return data;
  }

  function setupAdminForms() {
    var structureForm = document.querySelector("[data-fee-structure-form]");
    if (structureForm) {
      structureForm.addEventListener("submit", function (event) {
        event.preventDefault();
        api("/api/fees/structures", { method: "POST", body: formObject(structureForm) })
          .then(function () { structureForm.reset(); return loadAdmin(); })
          .catch(message);
      });
    }
    var assignForm = document.querySelector("[data-fee-assign-form]");
    if (assignForm) {
      assignForm.addEventListener("submit", function (event) {
        event.preventDefault();
        var data = formObject(assignForm);
        data.student_ids = Array.from(assignForm.querySelectorAll('input[name="student_ids"]:checked')).map(function (n) { return n.value; });
        data.structure_ids = Array.from(assignForm.querySelectorAll('input[name="structure_ids"]:checked')).map(function (n) { return n.value; });
        api("/api/fees/assignments", { method: "POST", body: data })
          .then(function (result) {
            setText("[data-fee-assign-result]",
              "Created " + result.created + ", reactivated " + result.reactivated +
              ", already assigned " + result.skipped + ".");
            return loadAdmin();
          }).catch(message);
      });
    }
    var paymentForm = document.querySelector("[data-fee-payment-form]");
    if (paymentForm) {
      paymentForm.addEventListener("submit", function (event) {
        event.preventDefault();
        api("/api/fees/payments", { method: "POST", body: formObject(paymentForm) })
          .then(function (result) {
            setText("[data-fee-status-text]", result.message);
            paymentForm.reset();
            return loadAdmin();
          }).catch(message);
      });
    }
    var verifyForm = document.querySelector("[data-fee-verify-form]");
    if (verifyForm) {
      verifyForm.addEventListener("submit", function (event) {
        event.preventDefault();
        if (!selectedPaymentId) { return; }
        api("/api/fees/payments/" + selectedPaymentId + "/verify",
          { method: "POST", body: formObject(verifyForm) })
          .then(function (result) {
            setText("[data-fee-status-text]", "Verified payment " + result.payment_id + ". Receipt " + result.receipt_no + ".");
            verifyForm.reset();
            return loadAdmin().then(function () { return openDetail(selectedPaymentId); });
          }).catch(message);
      });
    }
    var correctForm = document.querySelector("[data-fee-correct-form]");
    if (correctForm) {
      correctForm.addEventListener("submit", function (event) {
        event.preventDefault();
        if (!selectedPaymentId) { return; }
        api("/api/fees/payments/" + selectedPaymentId + "/correct",
          { method: "POST", body: formObject(correctForm) })
          .then(function (result) {
            setText("[data-fee-status-text]", "Correction #" + result.correction_type + " saved with audit history.");
            return loadAdmin().then(function () { return openDetail(selectedPaymentId); });
          }).catch(message);
      });
    }
    var previewButton = document.querySelector("[data-fee-preview-refresh]");
    if (previewButton) {
      previewButton.addEventListener("click", function () { loadPreview().catch(message); });
    }
    document.querySelectorAll("[data-fee-filter]").forEach(function (node) {
      node.addEventListener("change", function () { loadAdmin().catch(message); });
    });
  }

  // -------------------------------------------------------------------------
  // Student workspace
  // -------------------------------------------------------------------------

  function loadStudent() {
    return api("/api/fees/student/summary").then(function (data) {
      setText("[data-fee-student-total]", money(data.total_payable));
      setText("[data-fee-student-paid]", money(data.total_paid));
      setText("[data-fee-student-balance]", money(data.outstanding));
      setText("[data-fee-student-status]", data.status);
      setText("[data-fee-status-text]",
        "Loaded from verified fee records. Your account cannot mark a payment as paid.");
      fill("[data-fee-student-components]", (data.components || []).map(function (item) {
        return row([
          item.fee_head, item.course_code, item.year_label, item.semester_number,
          item.due_date || "—", money(item.payable), money(item.paid_amount),
          money(item.balance), item.status,
        ]);
      }), "No fee records are linked to your account yet.");
      return api("/api/fees/student/history");
    }).then(function (data) {
      fill("[data-fee-student-history]", (data.payments || []).map(function (item) {
        var receipt = "—";
        if (item.receipt_no && item.payment_status === "success") {
          var link = document.createElement("a");
          link.href = "/fees/receipt/" + item.payment_id + "/";
          link.textContent = item.receipt_no;
          receipt = link;
        }
        return row([receipt, item.fee_head, item.payment_date,
          money(item.amount_paid), item.payment_mode, item.payment_status]);
      }), "No payment records are linked to your account yet.");
    });
  }

  // -------------------------------------------------------------------------
  // Realtime notice — never renders payload data
  // -------------------------------------------------------------------------

  function startRealtimeNotice() {
    var notice = document.querySelector("[data-fee-notice]");
    if (!notice || !window.GMURealtime || typeof window.GMURealtime.on !== "function") { return; }
    var refresh = notice.querySelector("[data-fee-refresh]");
    if (refresh) { refresh.addEventListener("click", function () { window.location.reload(); }); }
    window.GMURealtime.on(function (event) {
      if (event && typeof event.event_type === "string" && event.event_type.indexOf("fee.") === 0) {
        notice.hidden = false;
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () {
      if (page === "admin") { setupAdminForms(); loadAdmin().catch(message); }
      else if (page === "student") { loadStudent().catch(message); }
      startRealtimeNotice();
    });
  } else {
    if (page === "admin") { setupAdminForms(); loadAdmin().catch(message); }
    else if (page === "student") { loadStudent().catch(message); }
    startRealtimeNotice();
  }
})();

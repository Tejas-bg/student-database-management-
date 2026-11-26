/* ==========================================================================
   GM University Management System — student-record live notice

   Student records stay authoritative on the server. This module never renders
   student data from a Socket.IO payload. It only shows a non-disruptive notice
   when another session changes a student record; the user decides when to
   reload, and the reload always fetches fresh data from MySQL.
   ========================================================================== */

(function () {
  "use strict";

  var banner = null;

  function ensureBanner() {
    if (banner) {
      return banner;
    }
    banner = document.createElement("div");
    banner.className = "nx-realtime-notice";
    banner.setAttribute("role", "status");
    banner.setAttribute("aria-live", "polite");
    banner.hidden = true;
    banner.innerHTML =
      "<span>Student records changed in another session. Refresh to load the saved data.</span>" +
      '<button type="button" class="nx-btn nx-btn--primary nx-btn--sm" data-student-refresh>Refresh records</button>';
    banner.querySelector("[data-student-refresh]").addEventListener("click", function () {
      window.location.reload();
    });
    var container = document.querySelector(".backend-wrap") || document.body;
    container.insertBefore(banner, container.firstChild);
    return banner;
  }

  function showNotice() {
    var element = ensureBanner();
    element.hidden = false;
  }

  function start() {
    if (!window.GMURealtime || typeof window.GMURealtime.on !== "function") {
      return;
    }
    window.GMURealtime.on(function (event) {
      if (!event || typeof event.event_type !== "string") {
        return;
      }
      if (event.event_type.indexOf("student.") === 0) {
        showNotice();
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();

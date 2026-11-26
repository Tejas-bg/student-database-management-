/* ==========================================================================
   Academic record live notice

   Course and subject data remains authoritative on the server. This module
   never renders a record from a Socket.IO payload; it only offers a refresh
   action when another session changes academic structure. The refresh always
   refetches from MySQL.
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
      "<span>Academic records changed in another session. Refresh to load the saved data.</span>" +
      '<button type="button" class="nx-btn nx-btn--primary nx-btn--sm" data-academics-refresh>Refresh records</button>';
    banner.querySelector("[data-academics-refresh]").addEventListener("click", function () {
      window.location.reload();
    });
    var container = document.querySelector(".backend-wrap") || document.body;
    container.insertBefore(banner, container.firstChild);
    return banner;
  }

  function start() {
    if (!window.GMURealtime || typeof window.GMURealtime.on !== "function") {
      return;
    }
    window.GMURealtime.on(function (event) {
      if (!event || typeof event.event_type !== "string") {
        return;
      }
      if (event.event_type.indexOf("course.") === 0 || event.event_type.indexOf("subject.") === 0) {
        ensureBanner().hidden = false;
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();

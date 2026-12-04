// The capture page: takes the job data the bookmarklet put after "#" in the address and
// posts it to Django with the normal form on the page (login cookie + CSRF token).
(function () {
  "use strict";

  const form = document.getElementById("capture-form");
  const hash = window.location.hash.slice(1);
  if (!form || !hash) return; // opened without the bookmarklet: the page explains it

  // Remove the data from the address, so reloading doesn't send it again.
  window.history.replaceState(null, "", window.location.pathname);
  try {
    form.elements.data.value = decodeURIComponent(hash);
  } catch {
    return; // not from our bookmarklet (broken % codes)
  }
  form.submit();
})();

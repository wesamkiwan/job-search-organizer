// Inbox: show the clicked posting on the right, without leaving the page.
//
// Every row is a normal link to the posting's page, so everything works without this
// script and on narrow screens (where the right-hand side is hidden). On wide screens a
// click is caught here instead: the row is marked as selected and HTMX loads the preview.
//
// Event delegation: ONE listener on the document handles clicks on every row, also on
// rows that HTMX puts on the page later (search, filter).
(function () {
  "use strict";

  const WIDE = window.matchMedia("(min-width: 1024px)"); // Tailwind's "lg"

  function rows() {
    return Array.from(document.querySelectorAll("[data-inbox-row]"));
  }

  function select(row) {
    rows().forEach((other) => other.removeAttribute("aria-current"));
    row.setAttribute("aria-current", "true");
    // htmx.ajax: the same request an hx-get attribute would make, started from code.
    htmx.ajax("GET", row.dataset.previewUrl, { target: "#inbox-preview", swap: "innerHTML" });
  }

  document.addEventListener("click", (event) => {
    const row = event.target.closest("[data-inbox-row]");
    // Ctrl/Cmd/Shift-click or a middle click: let the browser open the page as usual.
    if (!row || !WIDE.matches || event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0) {
      return;
    }
    event.preventDefault();
    select(row);
  });
})();

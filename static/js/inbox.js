// Inbox: show the selected posting on the right, and keyboard shortcuts.
//
// Every row is a normal link to the posting's page, so everything works without this
// script and on narrow screens (where the right-hand side is hidden). On wide screens a
// click is caught here instead: the row is marked as selected and HTMX loads the preview.
//
// Event delegation: ONE listener on the document handles every row and key, also for
// rows that HTMX puts on the page later (search, filter, Save/Ignore).
//
// The shortcuts don't do anything themselves: they click the buttons and links that are
// already on the page (data-action="save", ...). So a shortcut can never do something a
// click couldn't, and the server rules apply the same way.
(function () {
  "use strict";

  const WIDE = window.matchMedia("(min-width: 1024px)"); // Tailwind's "lg"

  // key -> the data-action of the button/link in the preview that the key clicks
  const ACTIONS = { s: "save", i: "ignore", a: "apply", o: "open-ad", e: "edit" };

  function rows() {
    return Array.from(document.querySelectorAll("[data-inbox-row]"));
  }

  function select(row) {
    rows().forEach((other) => other.removeAttribute("aria-current"));
    row.setAttribute("aria-current", "true");
    // htmx.ajax: the same request an hx-get attribute would make, started from code.
    htmx.ajax("GET", row.dataset.previewUrl, { target: "#inbox-preview", swap: "innerHTML" });
  }

  // Move the selection one row down (+1) or up (-1).
  function move(step) {
    const all = rows();
    if (!all.length) return;
    const current = all.findIndex((row) => row.getAttribute("aria-current") === "true");
    const next = all[Math.min(Math.max(current + step, 0), all.length - 1)];
    if (next === all[current]) return; // already at the first/last row
    select(next);
    next.focus({ preventScroll: true });
    next.scrollIntoView({ block: "nearest" });
  }

  function click(selector) {
    const element = document.querySelector(selector);
    if (element) element.click();
  }

  // Keys typed into a field are text, not shortcuts.
  function isTyping(target) {
    return target.closest("input, textarea, select, [contenteditable]") !== null;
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

  document.addEventListener("keydown", (event) => {
    if (!document.querySelector("[data-inbox]")) return; // not on the inbox page
    if (event.ctrlKey || event.metaKey || event.altKey || isTyping(event.target)) return;
    if (document.querySelector("dialog[open]")) return; // the help is open: Esc closes it

    const key = event.key;
    if (key === "?") {
      document.getElementById("shortcut-help").showModal();
    } else if (key === "/") {
      document.getElementById("id_q").focus();
    } else if (document.querySelector(".htmx-request")) {
      return; // HTMX adds this class while a request runs: wait for the answer first
    } else if (key === "u") {
      click("[data-action='undo']");
    } else if (!WIDE.matches) {
      return; // the keys below need the preview, which only wide screens show
    } else if (key === "j") {
      move(1);
    } else if (key === "k") {
      move(-1);
    } else if (ACTIONS[key]) {
      click(`#inbox-preview [data-action='${ACTIONS[key]}']`);
    } else {
      return; // not a shortcut: let the browser handle the key
    }
    event.preventDefault(); // e.g. "/" would otherwise open the browser's quick find
  });
})();

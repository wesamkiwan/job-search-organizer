// Application list, "Columns" dialog: drag the rows to change the column order.
//
// Nothing is sent here. The dialog is a normal GET form, and the browser sends the ticked
// checkboxes in the order they appear on the page, so moving a row in the DOM is all it
// takes: ?cols=stage&cols=company follows the new order.
//
// The dialog sits inside the results part, which HTMX replaces after every filter change,
// so the list is set up again after each swap (htmx:afterSettle).
(function () {
  "use strict";

  function setUp() {
    const list = document.querySelector("[data-column-list]");
    if (!list || !window.Sortable || list.dataset.sortableReady) return;
    list.dataset.sortableReady = "true"; // don't set up the same list twice
    Sortable.create(list, {
      handle: "[data-drag-handle]",
      draggable: "[data-column]",
      animation: 150,
      ghostClass: "opacity-40",
    });
  }

  document.addEventListener("DOMContentLoaded", setUp);
  document.addEventListener("htmx:afterSettle", setUp);
})();

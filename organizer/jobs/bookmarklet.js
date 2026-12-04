// The bookmarklet: runs on the job page you are looking at, when you click the bookmark.
// bookmarklet.py turns this file into a "javascript:..." link for the Settings page.
//
// It only reads. The data goes into the part of the address after "#", which the browser
// never sends to a server: the capture page of the organizer (capture.js) picks it up.
(() => {
  const meta = {};
  for (const name of ["og:title", "og:description", "twitter:title", "twitter:description", "description"]) {
    const tag = document.querySelector(`meta[property="${name}"], meta[name="${name}"]`);
    if (tag) meta[name] = tag.content;
  }
  // The job data that sites publish for Google. The limits keep the address short enough.
  const jsonLd = Array.from(document.querySelectorAll('script[type="application/ld+json"]'))
    .map((script) => script.textContent)
    .filter((text) => text.includes("JobPosting") && text.length < 100000)
    .slice(0, 3);
  const data = {
    url: location.href,
    title: document.title,
    meta: meta,
    json_ld: jsonLd,
    selection: String(getSelection()).slice(0, 50000),
  };
  const target = "__CAPTURE_URL__#" + encodeURIComponent(JSON.stringify(data));
  // A new tab; if the browser blocks that, this tab (the Back button returns to the job).
  if (!window.open(target)) location.href = target;
})();

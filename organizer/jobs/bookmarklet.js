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
  // LinkedIn and Indeed often show a job beside the list of results. Then the tab title and
  // the data above describe the search, but the page has a link to the job (its text is the
  // job title) and one to the company. Found by their addresses, not by the page's layout.
  const query = new URLSearchParams(location.search);
  const onPage = location.pathname.match(/\/jobs\/view\/(?:.*-)?(\d{5,})/);
  const jobId = query.get("vjk") || query.get("jk") || query.get("currentJobId") || (onPage && onPage[1]);
  const linkText = (matches) => {
    for (const link of document.links) {
      const text = matches(link) ? link.innerText.trim().split("\n")[0].trim() : "";
      if (text) return text.slice(0, 200);
    }
    return "";
  };
  const isJob = (link) => {
    const view = link.pathname.match(/\/jobs\/view\/(?:.*-)?(\d{5,})\/?$/);
    return (view && view[1] === jobId) || new URLSearchParams(link.search).get("jk") === jobId;
  };
  // Not inside a list item: that could be the company of another result.
  const isCompany = (link) => /^\/(company|cmp)\/./.test(link.pathname) && !link.closest("li");
  const data = {
    job_title: jobId ? linkText(isJob) : "",
    company: jobId ? linkText(isCompany) : "",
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

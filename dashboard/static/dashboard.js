/*
 * The dashboard's entire client-side script. Two listeners, no framework.
 *
 * Everything else on this page is server-rendered HTML and real <form> posts,
 * so this file is an enhancement rather than a dependency: with scripting off,
 * every button still works and every page still renders. What is lost is
 * partial swapping and the banner below, not function.
 *
 * NO CDN, NO BUNDLER, NO FRAMEWORK (locked stack, CLAUDE.md). Vendored htmx is
 * the only other script on the page.
 */

(function () {
  "use strict";

  var banner = document.getElementById("page-banner");
  var bannerText = document.getElementById("page-banner-text");
  var dismiss = document.getElementById("page-banner-dismiss");

  function show(message) {
    if (!banner || !bannerText) return;
    bannerText.textContent = message;
    banner.hidden = false;
  }

  if (dismiss) {
    dismiss.addEventListener("click", function () {
      banner.hidden = true;
    });
  }

  /*
   * 07-UI-SPEC's one exception: a route that crashed OUTSIDE the
   * success/failure fragment path it controls. Every state-changing route in
   * this dashboard returns HTTP 200 with its outcome encoded in the fragment,
   * so reaching this listener at all means something unhandled happened and
   * there is nothing specific to render.
   *
   * THE 403 IS SPLIT OUT, and it is the reason this listener earns its keep.
   * The CSRF token is issued once per PROCESS and never rotates (07-01, and
   * correct under D-57: a restart invalidating a page left open is the right
   * direction to fail). But this is a page an operator leaves open on a phone
   * for days. After a dashboard restart their next tap 403s -- no swap, no
   * message, a button that used to work now silently doing nothing, which reads
   * as a broken dashboard rather than as a stale tab. Naming the reload turns a
   * mute failure into an instruction.
   *
   * `textContent`, never innerHTML: the same reason no template here uses
   * `| safe`. A server message must not become markup.
   */
  document.body.addEventListener("htmx:responseError", function (event) {
    var status = event.detail && event.detail.xhr ? event.detail.xhr.status : 0;
    if (status === 403) {
      show(
        "This page has gone stale — its security token no longer matches the " +
          "server. Nothing was changed. Reload the page and try again."
      );
      return;
    }
    show(
      "Something went wrong. The page state may be out of date — refresh to check."
    );
  });

  /*
   * A dropped connection or a dashboard that went away mid-request. htmx fires
   * sendError rather than responseError for these, and without this the
   * operator gets the same silent no-op the 403 used to produce.
   */
  document.body.addEventListener("htmx:sendError", function () {
    show(
      "The dashboard could not be reached. Check the Tailscale connection — " +
        "nothing was changed."
    );
  });

  /*
   * The share queue's "Copy intro" button (routes/shares.py). The Clipboard API
   * needs a secure context and this dashboard is served over plain HTTP on the
   * tailnet, so the old select-and-copy path is the fallback that actually runs
   * there. `textContent` in, never markup.
   */
  document.body.addEventListener("click", function (event) {
    var button = event.target.closest ? event.target.closest("[data-copy-target]") : null;
    if (!button) return;
    var source = document.getElementById(button.getAttribute("data-copy-target"));
    if (!source) return;
    var text = source.textContent.trim();
    function done() {
      button.textContent = "Copied";
    }
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done);
      return;
    }
    var scratch = document.createElement("textarea");
    scratch.value = text;
    scratch.setAttribute("readonly", "");
    scratch.style.position = "fixed";
    scratch.style.opacity = "0";
    document.body.appendChild(scratch);
    scratch.select();
    try {
      if (document.execCommand("copy")) done();
    } finally {
      document.body.removeChild(scratch);
    }
  });
})();

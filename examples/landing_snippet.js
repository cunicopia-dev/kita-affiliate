/* kita-affiliate landing snippet.
 *
 * Captures ?aff=CODE (param name configurable), persists it to localStorage,
 * and fires the server-side click-track call. Cookie-free by design.
 *
 * Usage: <script src="/js/affiliate.js"
 *                 data-api-base="https://api.example.com"
 *                 data-param="aff"></script>
 */
(function () {
  var s = document.currentScript;
  var API_BASE = (s && s.dataset.apiBase) || "";
  var PARAM = (s && s.dataset.param) || "aff";
  var STORE_KEY = "kita_aff";

  function getParam(name) {
    try {
      return new URLSearchParams(window.location.search).get(name);
    } catch (e) {
      return null;
    }
  }

  var code = getParam(PARAM);
  if (code) {
    try {
      localStorage.setItem(STORE_KEY, code.toUpperCase());
    } catch (e) { /* storage unavailable: still track the click */ }
    if (API_BASE) {
      fetch(API_BASE + "/affiliate/track-click", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code: code, referrer: document.referrer || null }),
        keepalive: true
      }).catch(function () { /* tracking must never break the page */ });
    }
  }

  // Expose for your signup flow: read the stored code and send it with registration.
  window.kitaAffiliateCode = function () {
    if (code) return code.toUpperCase();
    try {
      return localStorage.getItem(STORE_KEY);
    } catch (e) {
      return null;
    }
  };
})();

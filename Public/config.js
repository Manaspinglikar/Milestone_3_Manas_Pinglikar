/*
 * Frontend configuration.
 *
 * `apiBase` is the origin of the FastAPI backend:
 *   - "" (default) calls the API on the same origin. This is correct when the
 *     backend serves the UI at http://127.0.0.1:8000/.
 *   - "http://127.0.0.1:8000" is needed when this folder is served separately
 *     (for example `python -m http.server 3000 --directory frontend`).
 *
 * You can also override it per visit with ?api=http://127.0.0.1:8000.
 */
window.MF_FAQ_CONFIG = {
  apiBase: "",
};

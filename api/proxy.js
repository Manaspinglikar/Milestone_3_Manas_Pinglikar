"use strict";

/**
 * Vercel Node function that proxies the small public API surface to the
 * Python backend (FastAPI + ChromaDB + Groq) running on Render.
 *
 * The static UI is served by Vercel from `frontend/`. Keeping the Python
 * stack off Vercel avoids the 500 MB function limit and the read-only
 * filesystem that ChromaDB needs for its SQLite/HNSW files.
 *
 * Configure the backend with the `BACKEND_URL` environment variable in the
 * Vercel project settings, for example:
 *
 *   BACKEND_URL=https://mf-faq-api.onrender.com
 *
 * Only the four known routes are proxied, so the function cannot be used as
 * an open relay. The question body is never logged here.
 */

const ALLOWED_PATHS = new Set(["ask", "examples", "schemes", "health"]);
const MAX_BODY_BYTES = 16 * 1024;
const FETCH_TIMEOUT_MS = 120_000;

function backendBase() {
  return (process.env.BACKEND_URL || "").replace(/\/+$/, "");
}

function sendJson(res, status, payload) {
  res.statusCode = status;
  res.setHeader("content-type", "application/json; charset=utf-8");
  res.setHeader("cache-control", "no-store");
  res.end(JSON.stringify(payload));
}

async function readBody(req) {
  if (req.body !== undefined && req.body !== null) {
    if (Buffer.isBuffer(req.body)) {
      return req.body;
    }
    if (typeof req.body === "string") {
      return req.body;
    }
    return JSON.stringify(req.body);
  }

  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > MAX_BODY_BYTES) {
      return null;
    }
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

module.exports = async function handler(req, res) {
  const url = new URL(req.url || "/", "https://vercel.local");
  const path = String(
    url.searchParams.get("path") ||
      (req.query && req.query.path) ||
      ""
  )
    .replace(/^\/+|\/+$/g, "")
    .toLowerCase();

  if (!ALLOWED_PATHS.has(path)) {
    return sendJson(res, 404, { detail: "Not found." });
  }

  if (req.method !== "GET" && req.method !== "POST") {
    res.setHeader("allow", "GET, POST");
    return sendJson(res, 405, { detail: "Method not allowed." });
  }

  const base = backendBase();
  if (!base) {
    return sendJson(res, 503, {
      detail: "Answer service is not configured.",
    });
  }

  if (Number(req.headers["content-length"] || 0) > MAX_BODY_BYTES) {
    return sendJson(res, 413, { detail: "Request body is too large." });
  }

  let body;
  if (req.method === "POST") {
    body = await readBody(req);
    if (body === null) {
      return sendJson(res, 413, { detail: "Request body is too large." });
    }
  }

  const forwardedFor =
    req.headers["x-forwarded-for"] ||
    (req.socket && req.socket.remoteAddress) ||
    "";
  const realIp = req.headers["x-real-ip"] || "";
  const headers = {
    "content-type": req.headers["content-type"] || "application/json",
    "x-forwarded-proto": "https",
  };
  if (forwardedFor) {
    headers["x-forwarded-for"] = forwardedFor;
  }
  if (realIp) {
    headers["x-real-ip"] = realIp;
  }
  if (req.headers["x-forwarded-host"]) {
    headers["x-forwarded-host"] = req.headers["x-forwarded-host"];
  }

  let upstream;
  try {
    upstream = await fetch(`${base}/api/${path}`, {
      method: req.method,
      headers,
      body: req.method === "GET" ? undefined : body,
      redirect: "manual",
      signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
    });
  } catch (error) {
    // Do not include the backend URL or provider details in the response.
    return sendJson(res, 502, {
      detail: "Answer service is unavailable.",
    });
  }

  const text = await upstream.text();
  res.statusCode = upstream.status;
  res.setHeader(
    "content-type",
    upstream.headers.get("content-type") || "application/json; charset=utf-8"
  );
  res.setHeader("cache-control", "no-store");

  const retryAfter = upstream.headers.get("retry-after");
  if (retryAfter) {
    res.setHeader("retry-after", retryAfter);
  }

  res.end(text);
};

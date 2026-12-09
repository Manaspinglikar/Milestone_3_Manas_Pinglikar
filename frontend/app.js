/* Facts-only FAQ frontend: no framework, no build step, no innerHTML. */
(() => {
  "use strict";

  const config = window.MF_FAQ_CONFIG || {};
  const queryBase = new URLSearchParams(window.location.search).get("api");
  const API_BASE = (queryBase || config.apiBase || "").replace(/\/+$/, "");

  const FALLBACK_EXAMPLES = [
    "What is the expense ratio of the Flexi Cap Fund?",
    "What is the ELSS lock-in period?",
    "What is the minimum SIP for the Nifty 500 Index Fund?",
  ];

  const els = {
    form: document.getElementById("ask-form"),
    input: document.getElementById("question"),
    send: document.getElementById("send"),
    counter: document.getElementById("counter"),
    examples: document.getElementById("examples"),
    emptyState: document.getElementById("empty-state"),
    messages: document.getElementById("messages"),
    conversation: document.getElementById("conversation"),
    schemeSelect: document.getElementById("scheme-select"),
    status: document.getElementById("sr-status"),
  };

  const URL_RE = /https?:\/\/[^\s<>"')\]]+/g;
  const TRAILING_PUNCTUATION = /[.,;:!?)\]}'"]+$/;
  let busy = false;

  const reduceMotion = () =>
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function cleanUrl(raw) {
    return raw.replace(TRAILING_PUNCTUATION, "");
  }

  function firstUrl(text) {
    const match = String(text || "").match(URL_RE);
    return match ? cleanUrl(match[0]) : null;
  }

  function hostLabel(url) {
    try {
      return new URL(url).hostname.replace(/^www\./, "");
    } catch {
      return "the official page";
    }
  }

  function stripFactsNote(text) {
    return String(text || "").replace(/\*Facts-only\. No investment advice\.\*/gi, "");
  }

  function tidyAnswer(text) {
    return stripFactsNote(text)
      .replace(/Last updated from sources:[^\n]*/gi, "")
      .replace(URL_RE, "")
      .replace(/^[ \t]*Source:[ \t]*$/gim, "")
      .replace(/Source:[ \t]*(?=\n|$)/gi, "")
      .replace(/[ \t]+([.,;:!?])/g, "$1")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
  }

  function tidyRefusal(text) {
    return stripFactsNote(text)
      .replace(URL_RE, "")
      .replace(/[ \t]+([.,;:!?])/g, "$1")
      .replace(/[ \t]{2,}/g, " ")
      .replace(/[\s.]+$/, "")
      .trim();
  }

  function paragraphs(text) {
    return text
      .split(/\n{2,}/)
      .map((part) => part.replace(/\s*\n\s*/g, " ").trim())
      .filter(Boolean);
  }

  function announce(message) {
    els.status.textContent = "";
    window.setTimeout(() => {
      els.status.textContent = message;
    }, 40);
  }

  function scrollToEnd() {
    const last = els.messages.lastElementChild;
    if (!last) return;
    last.scrollIntoView({
      block: "end",
      behavior: reduceMotion() ? "auto" : "smooth",
    });
  }

  function addMessage(role, variant) {
    const message = el("article", `message message--${role}`);
    message.append(
      el("p", "message-label", role === "user" ? "You" : "Assistant")
    );
    const card = el("div", `card card--${variant}`);
    message.append(card);
    els.messages.append(message);
    scrollToEnd();
    return card;
  }

  function appendBody(card, text, className) {
    paragraphs(text).forEach((part) => {
      card.append(el("p", className || "answer-text", part));
    });
  }

  function externalLink(href, text, className) {
    const link = el("a", className, text);
    link.href = href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    return link;
  }

  function showUserMessage(question) {
    const card = addMessage("user", "user");
    card.append(el("p", "user-text", question));
  }

  function showLoading() {
    const card = addMessage("assistant", "loading");
    card.setAttribute("aria-busy", "true");
    card.append(el("span", "sr-only", "Searching the official pages…"));
    for (let index = 0; index < 3; index += 1) {
      card.append(el("span", `loading-bar loading-bar--${index + 1}`));
    }
    announce("Searching the official pages.");
    return card;
  }

  function renderAnswer(payload) {
    const card = addMessage("assistant", "answer");
    const body = tidyAnswer(payload.answer);
    if (body) {
      appendBody(card, body);
    }
    if (payload.citation_url) {
      const citation = el("p", "citation");
      citation.append(el("span", "citation-label", "Source"));
      citation.append(
        externalLink(
          payload.citation_url,
          payload.citation_url,
          "citation-link"
        )
      );
      card.append(citation);
    }
    if (payload.source_updated_at) {
      card.append(
        el(
          "p",
          "updated",
          `Last updated from sources: ${payload.source_updated_at}`
        )
      );
    }
    announce("Answer received.");
  }

  function renderRefusal(payload) {
    const url = firstUrl(payload.answer);
    const card = addMessage("assistant", "refusal");
    card.append(el("p", "card-kicker", "Facts-only response"));
    appendBody(card, tidyRefusal(payload.answer));
    if (url) {
      card.append(
        externalLink(
          url,
          `Learn more on ${hostLabel(url)}`,
          "educational-link"
        )
      );
    }
    announce("Refusal received.");
  }

  function renderInfo(payload) {
    const url = payload.citation_url || firstUrl(payload.answer);
    const card = addMessage("assistant", "info");
    const body = tidyAnswer(payload.answer);
    if (body) {
      appendBody(card, body);
    } else {
      card.append(
        el(
          "p",
          "answer-text",
          "I couldn’t find that in the official pages for the five approved schemes."
        )
      );
    }
    if (url) {
      card.append(
        externalLink(
          url,
          `Browse the schemes on ${hostLabel(url)}`,
          "educational-link"
        )
      );
    }
    announce("No matching fact found.");
  }

  function renderNotice(kicker, message) {
    const card = addMessage("assistant", "notice");
    card.append(el("p", "card-kicker", kicker));
    if (message) appendBody(card, tidyAnswer(message));
    announce(kicker);
  }

  function fallbackError() {
    renderNotice(
      "Can’t reach the answer service",
      "Please check that the backend is running and try again in a moment."
    );
  }

  function renderErrorResponse(status, payload) {
    if (status === 400) {
      renderNotice(
        "Privacy check",
        (payload && payload.detail) ||
          "I can’t accept personal or financial identifiers. Please ask a general question without PAN, Aadhaar, account numbers, OTPs, e-mail addresses or phone numbers."
      );
      return;
    }
    if (status === 422) {
      renderNotice(
        "Check the question",
        "Please keep your question between 1 and 500 characters."
      );
      return;
    }
    if (status === 429) {
      renderNotice(
        "Too many questions",
        "Please wait a moment before asking another question."
      );
      return;
    }
    if (status === 503) {
      renderNotice(
        "Answer service unavailable",
        (payload && payload.detail) ||
          "I couldn’t generate an answer right now. Please try again shortly."
      );
      return;
    }
    renderNotice(
      "Something went wrong",
      "I couldn’t answer that just now. Please try again in a moment."
    );
  }

  async function ask(question) {
    if (busy) return;
    busy = true;
    els.send.disabled = true;
    els.input.disabled = true;
    els.emptyState.hidden = true;

    showUserMessage(question);
    els.input.value = "";
    updateCounter();
    autoGrow();

    const loading = showLoading();
    try {
      const response = await fetch(`${API_BASE}/api/ask`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question }),
      });

      let payload = null;
      try {
        payload = await response.json();
      } catch {
        payload = null;
      }

      loading.remove();

      if (response.ok && payload) {
        if (payload.refused) renderRefusal(payload);
        else if (payload.citation_url && payload.source_updated_at) {
          renderAnswer(payload);
        } else {
          renderInfo(payload);
        }
        return;
      }
      renderErrorResponse(response.status, payload);
    } catch {
      loading.remove();
      fallbackError();
    } finally {
      busy = false;
      els.send.disabled = false;
      els.input.disabled = false;
      els.input.focus();
    }
  }

  function renderChips(questions) {
    els.examples.replaceChildren();
    questions.slice(0, 3).forEach((question) => {
      const chip = el("button", "chip", question);
      chip.type = "button";
      chip.addEventListener("click", () => ask(question));
      els.examples.append(chip);
    });
  }

  function renderSchemes(schemes) {
    schemes.forEach((scheme) => {
      const option = el("option", null, scheme.scheme_name);
      option.value = scheme.scheme_name;
      els.schemeSelect.append(option);
    });
  }

  async function loadMetadata() {
    const [examplesResult, schemesResult] = await Promise.allSettled([
      fetch(`${API_BASE}/api/examples`),
      fetch(`${API_BASE}/api/schemes`),
    ]);

    let questions = FALLBACK_EXAMPLES;
    if (examplesResult.status === "fulfilled" && examplesResult.value.ok) {
      try {
        const list = await examplesResult.value.json();
        if (Array.isArray(list) && list.length) {
          questions = list.filter((item) => typeof item === "string" && item);
        }
      } catch {
        questions = FALLBACK_EXAMPLES;
      }
    }
    renderChips(questions.length ? questions : FALLBACK_EXAMPLES);

    if (schemesResult.status === "fulfilled" && schemesResult.value.ok) {
      try {
        const list = await schemesResult.value.json();
        if (Array.isArray(list)) {
          renderSchemes(
            list.filter((item) => item && item.scheme_name && item.scheme_id)
          );
        }
      } catch {
        /* the selector is optional */
      }
    }
  }

  function updateCounter() {
    els.counter.textContent = `${els.input.value.length} / 500`;
  }

  function autoGrow() {
    els.input.style.height = "auto";
    els.input.style.height = `${Math.min(els.input.scrollHeight, 160)}px`;
  }

  els.form.addEventListener("submit", (event) => {
    event.preventDefault();
    const question = els.input.value.trim();
    if (!question || question.length > 500) {
      updateCounter();
      els.input.focus();
      return;
    }
    ask(question);
  });

  els.input.addEventListener("input", () => {
    updateCounter();
    autoGrow();
  });

  els.input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      els.form.requestSubmit();
    }
  });

  els.schemeSelect.addEventListener("change", () => {
    const scheme = els.schemeSelect.value;
    els.schemeSelect.value = "";
    if (!scheme) return;
    els.input.value = `What is the expense ratio of ${scheme}?`;
    updateCounter();
    autoGrow();
    els.input.focus();
  });

  updateCounter();
  loadMetadata();
})();

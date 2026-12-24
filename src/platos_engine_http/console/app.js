"use strict";

(function () {
  const turnForm = document.getElementById("turn-form");
  const turnText = document.getElementById("turn-text");
  const turnMessage = document.getElementById("turn-message");
  const routingBody = document.getElementById("routing-body");
  const turnStatus = document.getElementById("turn-status");
  const turnAnswer = document.getElementById("turn-answer");
  const turnErrors = document.getElementById("turn-errors");
  const projectionSummary = document.getElementById("projection-summary");
  const omittedBox = document.getElementById("omitted");
  const projectionBox = document.getElementById("projection");
  const refreshButton = document.getElementById("refresh-state");

  const POLL_INTERVAL_MS = 700;
  const MAX_POLLS = 60;

  function setText(node, value) {
    node.textContent = value === undefined || value === null ? "" : String(value);
  }

  function describeError(body) {
    if (body && body.error) {
      const error = body.error;
      const parts = [error.code, error.message];
      if (error.current_seq !== null && error.current_seq !== undefined) {
        parts.push("current_seq " + error.current_seq);
      }
      if (error.retryable) {
        parts.push("retryable: " + error.retryable);
      }
      return parts.join(" - ");
    }
    return "the request failed";
  }

  async function postJson(path, body) {
    const response = await fetch(path, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    const payload = await response.json();
    if (!response.ok) {
      throw new Error(describeError(payload));
    }
    return payload;
  }

  async function getJson(path) {
    const response = await fetch(path);
    const payload = await response.json();
    if (!response.ok) {
      throw new Error(describeError(payload));
    }
    return payload;
  }

  function renderFacts(target, entries) {
    target.textContent = "";
    entries.forEach(function (entry) {
      const term = document.createElement("dt");
      term.textContent = entry[0];
      const value = document.createElement("dd");
      value.textContent = entry[1];
      target.appendChild(term);
      target.appendChild(value);
    });
  }

  function renderProjection(payload) {
    const projected = payload.projected || {};
    const omitted = payload.omitted || {};
    const omittedNames = Object.keys(omitted);
    const omittedTotal = omittedNames.reduce(function (sum, name) {
      return sum + (Number(omitted[name]) || 0);
    }, 0);

    setText(
      projectionSummary,
      "seq " +
        payload.seq +
        " - complete: " +
        (payload.complete ? "yes" : "no") +
        " - omitted entries: " +
        omittedTotal
    );

    omittedBox.textContent =
      omittedTotal === 0
        ? "Omitted entries: none. The projection is complete."
        : "Omitted entries: " +
          omittedNames
            .map(function (name) {
              return name + " (" + omitted[name] + ")";
            })
            .join(", ") +
          ". The projection is not the whole board.";

    projectionBox.textContent = "";
    Object.keys(projected).forEach(function (name) {
      const section = document.createElement("div");
      section.className = "section";
      const heading = document.createElement("h3");
      heading.textContent = name;
      section.appendChild(heading);
      const list = document.createElement("ul");
      const value = projected[name];
      const entries =
        value && typeof value === "object" && !Array.isArray(value)
          ? Object.keys(value).map(function (key) {
              return key + " = " + JSON.stringify(value[key]);
            })
          : [JSON.stringify(value)];
      entries.forEach(function (entry) {
        const item = document.createElement("li");
        item.textContent = entry;
        list.appendChild(item);
      });
      section.appendChild(list);
      projectionBox.appendChild(section);
    });
  }

  async function loadProjection() {
    try {
      const payload = await getJson("/v1/state/diff");
      renderProjection(payload);
    } catch (error) {
      setText(projectionSummary, "The projection could not be read: " + error.message);
    }
  }

  async function pollTurn(turnId) {
    for (let attempt = 0; attempt < MAX_POLLS; attempt += 1) {
      const result = await getJson("/v1/turns/" + encodeURIComponent(turnId));
      setText(
        turnStatus,
        "turn " +
          result.turn_id +
          " - status: " +
          result.status +
          " - final_seq: " +
          result.final_seq
      );
      if (result.status !== "running") {
        return result;
      }
      await new Promise(function (resolve) {
        setTimeout(resolve, POLL_INTERVAL_MS);
      });
    }
    throw new Error("the turn did not settle within " + MAX_POLLS + " polls");
  }

  turnForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    const text = turnText.value.trim();
    if (!text) {
      setText(turnMessage, "A turn needs some text.");
      return;
    }
    const button = document.getElementById("submit-turn");
    button.disabled = true;
    turnErrors.textContent = "";
    turnAnswer.textContent = "";
    setText(turnMessage, "Submitting the turn.");
    try {
      const started = await postJson("/v1/turns", { text: text });
      renderFacts(routingBody, [
        ["turn id", started.turn_id],
        ["status", started.status],
        ["action", started.action],
        ["rule", started.rule],
        ["base_seq", started.base_seq],
        ["filler phrase", started.filler_phrase || "(none)"],
      ]);
      setText(turnMessage, "The turn was accepted. Reading its result.");
      const settled = await pollTurn(started.turn_id);
      setText(turnAnswer, settled.answer || "(no answer)");
      const errors = settled.errors || [];
      errors.forEach(function (error) {
        const item = document.createElement("li");
        item.textContent = error.code + " - " + error.message;
        turnErrors.appendChild(item);
      });
      await loadProjection();
    } catch (error) {
      setText(turnMessage, "The turn failed: " + error.message);
    } finally {
      button.disabled = false;
    }
  });

  refreshButton.addEventListener("click", loadProjection);

  loadProjection();
})();

"use strict";

// The operations dashboard: reads GET /summary and the first 50 rows of GET /exposures with
// the ops token, and shows them. Nothing is loaded from any other host.
(function () {
  const SHOWN = 50;
  const $ = (id) => document.getElementById(id);
  const form = $("open-form"), token = $("token"), openButton = $("open");
  const refreshButton = $("refresh"), ecosystem = $("ecosystem");
  const fleet = $("fleet"), rows = $("exposures"), empty = $("empty"), count = $("count");
  const error = $("error"), errorText = $("error-text"), stale = $("stale"), staleText = $("stale-text");
  const status = $("status");
  let latest = 0;   // the newest read; an older one that answers late is dropped
  let shownToken = null;

  class Refused extends Error {}

  async function read(path, bearer) {
    const response = await fetch(path, { headers: { Authorization: "Bearer " + bearer }, cache: "no-store" });
    if (response.status === 401 || response.status === 403) {
      throw new Refused(response.status === 401
        ? "That token is not known. Enter the ops token and open again."
        : "That token is not the ops token. Only operations can see the whole fleet.");
    }
    if (!response.ok) throw new Error("The service answered " + response.status + ".");
    return response.json();
  }

  function setBusy(busy, what) {
    openButton.disabled = refreshButton.disabled = ecosystem.disabled = busy;
    if (busy) status.textContent = what;
  }

  async function load(bearer, what) {
    const mine = ++latest;
    setBusy(true, what);
    try {
      const query = new URLSearchParams({ limit: String(SHOWN) });
      if (ecosystem.value) query.set("ecosystem", ecosystem.value);
      const [summary, listed] = await Promise.all([
        read("/summary", bearer), read("/exposures?" + query, bearer)]);
      if (mine !== latest) return;
      show(summary, listed.exposures);
      shownToken = bearer;
      error.hidden = stale.hidden = true;
      fleet.classList.remove("stale");
      fleet.hidden = false;
      status.textContent = "Fleet as of day " + summary.day;
    } catch (failure) {
      if (mine !== latest) return;
      if (failure instanceof Refused || shownToken === null) {
        hideFleet();
        errorText.textContent = failure instanceof Refused ? failure.message
          : "The service could not be reached. Check the connection and open again.";
        error.hidden = false;
        status.textContent = "Not open";
      } else {
        staleText.textContent = "Could not refresh: " + failure.message +
          " The figures below are from the last good read and may be old.";
        stale.hidden = false;
        fleet.classList.add("stale");
        status.textContent = "Showing old figures";
      }
    } finally {
      if (mine === latest) setBusy(false);
    }
  }

  function hideFleet() {
    fleet.hidden = true;
    stale.hidden = true;
    shownToken = null;
    rows.replaceChildren();
  }

  function show(summary, exposures) {
    for (const [field, id] of [["day", "summary-day"], ["open_exposures", "summary-open-exposures"],
      ["overdue", "summary-overdue"], ["exploited_open", "summary-exploited-open"], ["risk", "summary-risk"]]) {
      $(id).textContent = String(summary[field]);
    }
    rows.replaceChildren(...exposures.map(row));
    const scope = ecosystem.value ? "in " + ecosystem.value : "in every ecosystem";
    empty.hidden = exposures.length > 0;
    empty.textContent = "No open exposures " + scope + ". Choose another ecosystem, or refresh after the next scan.";
    count.textContent = exposures.length === 0 ? ""
      : "The first " + exposures.length + " open exposures " + scope + ", by deployment and advisory.";
  }

  function state(e) {
    return e.exploited ? "exploited" : e.overdue ? "overdue" : "open";
  }

  function row(e) {
    const id = "exposure-" + e.deployment_id + "/" + e.advisory_id;
    const tr = document.createElement("tr");
    tr.dataset.testid = id;
    const cell = (label, text, suffix, className) => {
      const td = document.createElement("td");
      td.dataset.label = label;
      td.textContent = text;
      if (suffix) td.dataset.testid = id + suffix;
      if (className) td.className = className;
      tr.append(td);
      return td;
    };
    cell("Deployment", e.deployment_id, null, "mono");
    cell("Advisory", e.advisory_id, null, "mono");
    cell("Package", e.ecosystem + " " + e.package, "-package", "mono");
    cell("Version", e.version, "-version", "mono");
    cell("Fix by", String(e.fix_by), "-due", "num");
    const badge = document.createElement("span");
    badge.className = "state state-" + state(e);
    badge.dataset.testid = id + "-state";
    badge.textContent = state(e);
    cell("State", "").append(badge);
    return tr;
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    load(token.value.trim(), "Opening the fleet...");
  });
  refreshButton.addEventListener("click", () => load(token.value.trim(), "Refreshing..."));
  $("retry").addEventListener("click", () => load(token.value.trim(), "Trying again..."));
  ecosystem.addEventListener("change", () => {
    if (shownToken !== null) load(token.value.trim(), "Loading " + (ecosystem.value || "every ecosystem") + "...");
  });
})();

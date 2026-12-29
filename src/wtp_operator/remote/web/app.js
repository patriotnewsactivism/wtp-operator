(() => {
  "use strict";

  const view = document.getElementById("view");
  const subtitle = document.getElementById("subtitle");
  const live = document.getElementById("live");
  const liveLabel = document.getElementById("live-label");
  const logoutBtn = document.getElementById("logout");
  const modalRoot = document.getElementById("modal-root");

  const state = {
    screen: "loading",
    session: null,
    overview: null,
    drafts: {},
    skydiveText: "",
    skydiveResult: null,
    skydiveBusy: false,
    skydiveHeard: "",
    skydiveSpoken: "",
    skydiveTier: null,
    skydiveLines: [],
    skydiveListening: null,
    skydiveVoiceWanted: false,
    skydiveSpeaking: false,
    skydiveVoiceFailures: 0,
    skydiveVoiceTimer: null,
    voiceReply: readVoiceReply(),
    modalOpen: false,
    pollTimer: null,
    closeDesktop: null,
    fleet: null,
    fleetProbes: Object.create(null),
    fleetBusy: Object.create(null),
    terminalHost: "",
    terminalHistory: Object.create(null),
    terminalCursor: Object.create(null),
    terminalLog: [],
    terminalBusy: false,
    terminalDraft: "",
    sessionGen: 0,
  };

  const SYSTEM_LABELS = {
    mac: "macOS",
    windows: "Windows",
    linux: "Linux",
    android: "Android / Termux",
  };

  const TARGET_OPTIONS = [
    ["windows", "Windows PC"],
    ["mac-mini", "Mac mini"],
    ["linux-mint", "Linux Mint (X11)"],
    ["hermes-contabo", "Hermes server"],
    ["vast-production", "Vast GPU worker"],
  ];

  const PROFILE_FIELDS = [
    ["full_name", "Full name", "text"],
    ["first_name", "First name", "text"],
    ["last_name", "Last name", "text"],
    ["email", "Email", "email"],
    ["phone", "Phone", "tel"],
    ["company", "Company", "text"],
    ["address", "Address", "text"],
    ["city", "City", "text"],
    ["state", "State", "text"],
    ["zip", "ZIP / postal code", "text"],
    ["country", "Country", "text"],
    ["username", "Username", "text"],
    ["website", "Website", "url"],
  ];

  // ---------- helpers ----------
  async function api(path, { method = "GET", body } = {}) {
    const options = { method, credentials: "same-origin", headers: {} };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    const response = await fetch(path, options);
    let data = null;
    try {
      data = await response.json();
    } catch (_) {
      data = null;
    }
    if (!response.ok) {
      const message = (data && data.detail) || `Request failed (${response.status})`;
      const error = new Error(message);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function readVoiceReply() {
    try {
      return window.localStorage.getItem("wtp-voice-reply") !== "off";
    } catch (_) {
      return true;
    }
  }

  // Speak one sentence. Voice replies are a bonus, never a blocker: a browser
  // without speech support simply stays quiet. The mic stays shut while the desk
  // talks, so it never hears its own reply, and opens again when the sentence ends.
  let speechToken = 0;
  function voiceSay(text) {
    const sentence = String(text || "").trim();
    if (!sentence || !state.voiceReply) return;
    const synth = window.speechSynthesis;
    if (!synth || typeof window.SpeechSynthesisUtterance !== "function") return;
    const token = ++speechToken;
    let watchdog = null;
    const done = () => {
      if (token !== speechToken) return; // a newer reply owns the mic
      if (watchdog) clearTimeout(watchdog);
      state.skydiveSpeaking = false;
      skydiveVoiceResume();
    };
    try {
      synth.cancel();
      const utterance = new window.SpeechSynthesisUtterance(sentence);
      utterance.lang = "en-US";
      utterance.rate = 1.05;
      utterance.onend = done;
      utterance.onerror = done;
      state.skydiveSpeaking = true;
      // A browser with no voices can swallow the sentence without ever firing
      // onend; the mic still re-opens instead of staying shut.
      watchdog = setTimeout(done, 15000);
      synth.speak(utterance);
    } catch (_) {
      if (watchdog) clearTimeout(watchdog);
      state.skydiveSpeaking = false;
      /* the result stays on screen even when speaking fails */
    }
  }

  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[char]));
  }

  function rel(stamp) {
    if (!stamp) return "never";
    const then = new Date(stamp).getTime();
    if (Number.isNaN(then)) return "unknown";
    const seconds = Math.max(0, Math.round((Date.now() - then) / 1000));
    if (seconds < 5) return "just now";
    if (seconds < 60) return `${seconds}s ago`;
    if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`;
    if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`;
    return `${Math.floor(seconds / 86400)}d ago`;
  }

  let toastTimer = null;
  function toast(message, bad = false) {
    let node = document.querySelector(".toast");
    if (!node) {
      node = document.createElement("div");
      node.className = "toast";
      document.body.appendChild(node);
    }
    node.textContent = message;
    node.classList.toggle("bad", bad);
    requestAnimationFrame(() => node.classList.add("show"));
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => node.classList.remove("show"), 2600);
  }

  function setChrome({ signedIn, live: showLive }) {
    logoutBtn.hidden = !signedIn;
    live.hidden = !showLive;
  }

  function stopPolling() {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  }

  // ---------- setup ----------
  function showSetup() {
    state.screen = "setup";
    setChrome({ signedIn: false, live: false });
    subtitle.textContent = "First run on this desk";
    view.innerHTML = `
      <section class="hero">
        <h2>Claim this remote desk</h2>
        <p>Choose a PIN you will type on your phone. It is the only way in, so make it
           something you remember but nobody else guesses.</p>
      </section>
      <form class="card" id="setup-form" novalidate>
        <div id="setup-error"></div>
        <div class="notice">Do this now, before you open this address on a network you do not trust.</div>
        <div class="field">
          <label for="pin">New PIN</label>
          <input id="pin" class="pin" type="password" inputmode="numeric" autocomplete="new-password"
                 minlength="6" required placeholder="At least 6 characters" />
        </div>
        <div class="field">
          <label for="pin2">Repeat PIN</label>
          <input id="pin2" class="pin" type="password" inputmode="numeric" autocomplete="new-password"
                 minlength="6" required placeholder="Same PIN again" />
        </div>
        <button class="btn primary block" type="submit" id="setup-submit">Claim this desk</button>
      </form>
    `;

    const form = document.getElementById("setup-form");
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const pin = document.getElementById("pin").value;
      const again = document.getElementById("pin2").value;
      const errorBox = document.getElementById("setup-error");
      errorBox.innerHTML = "";
      if (pin.length < 6) {
        errorBox.innerHTML = `<p class="error">Use at least 6 characters.</p>`;
        return;
      }
      if (pin !== again) {
        errorBox.innerHTML = `<p class="error">The two PINs do not match.</p>`;
        return;
      }
      const button = document.getElementById("setup-submit");
      button.disabled = true;
      try {
        await api("/api/setup", { method: "POST", body: { pin } });
        await openDashboard();
      } catch (error) {
        button.disabled = false;
        errorBox.innerHTML = `<p class="error">${esc(error.message)}</p>`;
      }
    });
  }

  // ---------- login ----------
  function showLogin(message = "") {
    state.sessionGen += 1;
    state.terminalBusy = false;
    state.screen = "login";
    setChrome({ signedIn: false, live: false });
    subtitle.textContent = "Enter your PIN";
    view.innerHTML = `
      <section class="hero">
        <h2>Welcome back</h2>
        <p>Your computers are waiting. Enter the PIN you set on this desk.</p>
      </section>
      <form class="card" id="login-form" novalidate>
        <div id="login-error">${message ? `<p class="error">${esc(message)}</p>` : ""}</div>
        <div class="field">
          <label for="pin">PIN</label>
          <input id="pin" class="pin" type="password" inputmode="numeric"
                 autocomplete="current-password" required autofocus placeholder="Your PIN" />
        </div>
        <button class="btn primary block" type="submit" id="login-submit">Unlock</button>
      </form>
    `;

    const form = document.getElementById("login-form");
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const pin = document.getElementById("pin").value;
      const button = document.getElementById("login-submit");
      const errorBox = document.getElementById("login-error");
      button.disabled = true;
      try {
        await api("/api/login", { method: "POST", body: { pin } });
        await openDashboard();
      } catch (error) {
        button.disabled = false;
        errorBox.innerHTML = `<p class="error">${esc(error.message)}</p>`;
      }
    });
  }

  // ---------- dashboard ----------
  async function openDashboard() {
    state.screen = "dashboard";
    setChrome({ signedIn: true, live: true });
    subtitle.textContent = "Steer your studio computers from your phone";
    view.innerHTML = `<div class="card empty">Loading your computers…</div>`;
    await refresh();
    stopPolling();
    state.pollTimer = setInterval(() => {
      if (state.screen === "dashboard" && !state.modalOpen && !document.hidden) refresh();
    }, 2500);
  }

  async function refresh() {
    try {
      state.overview = await api("/api/overview");
    } catch (error) {
      if (error.status === 401) {
        stopPolling();
        showLogin("Your session ended. Sign in again.");
        return;
      }
      toast(error.message, true);
      return;
    }
    try {
      state.fleet = await api("/api/fleet");
    } catch (error) {
      if (error.status === 401) {
        stopPolling();
        showLogin("Your session ended. Sign in again.");
        return;
      }
      state.fleet = {
        available: false,
        reason: "error",
        message: error.message || "The SSH fleet could not be loaded.",
        computers: (state.fleet && state.fleet.computers) || [],
      };
    }
    renderDashboard();
    if (state.screen === "terminal") renderTerminal();
  }

  function deviceCard(device) {
    const draft = state.drafts[device.id] || "";
    const buttons = device.actions
      .filter((action) => !action.needs_draft_id)
      .map((action) => `
        <button class="btn${action.confirm ? " confirm" : ""}" type="button"
                data-act="send" data-device="${esc(device.id)}"
                data-action="${esc(action.key)}">${esc(action.label)}</button>`)
      .join("");

    const draftAction = device.actions.find((action) => action.needs_draft_id);
    const draftRow = draftAction ? `
      <div class="draft-row">
        <input type="number" inputmode="numeric" min="1" placeholder="Draft post ID"
               aria-label="Draft post ID" value="${esc(draft)}"
               data-draft-for="${esc(device.id)}" />
        <button class="btn" type="button" data-act="send-draft" data-device="${esc(device.id)}"
                data-action="${esc(draftAction.key)}">Open draft</button>
      </div>` : "";

    return `
      <article class="card device" data-device-card="${esc(device.id)}">
        <div class="device-head">
          <div>
            <h3 class="device-name">${esc(device.name)}</h3>
            <p class="device-meta">
              <span class="badge">${esc(device.target_label)}</span>
            </p>
          </div>
          <span class="state ${device.online ? "online" : ""}">
            <span class="dot"></span>${device.online ? "Online" : "Offline"}
          </span>
        </div>
        ${device.desktop ? `<button class="btn primary block desktop-open" type="button"
          data-act="desktop" data-device="${esc(device.id)}" data-name="${esc(device.name)}">Control desktop</button>` : ""}
        <div class="actions">${buttons}</div>
        ${draftRow}
        <div class="device-foot">
          <span class="seen">seen ${esc(rel(device.last_seen))}</span>
          <button class="link-btn" type="button" data-act="remove" data-device="${esc(device.id)}"
                  data-name="${esc(device.name)}">Remove</button>
        </div>
      </article>`;
  }

  function activityRow(command) {
    const statusLabel = {
      queued: "Queued",
      delivered: "Sent",
      done: "Done",
      failed: "Failed",
    }[command.status] || command.status;
    const title = command.label + (command.draft_id ? ` #${command.draft_id}` : "");
    const detail = command.detail ? ` · ${command.detail}` : "";
    return `
      <div class="entry">
        <div class="entry-main">
          <p class="entry-title">${esc(title)}</p>
          <p class="entry-sub">${esc(command.device_name)} · ${esc(rel(command.created_at))}${esc(detail)}</p>
        </div>
        <span class="chip ${esc(command.status)}">${esc(statusLabel)}</span>
      </div>`;
  }

  function skydiveResultMarkup() {
    const result = state.skydiveResult;
    if (!result) {
      if (state.skydiveBusy) {
        const heard = state.skydiveHeard
          ? `<p class="skydive-request">“${esc(state.skydiveHeard)}”</p>`
          : "";
        const stage = state.skydiveTier
          ? (state.skydiveSpoken || "Matched — preparing the command…")
          : "Listening to the request…";
        const lines = state.skydiveLines.length
          ? `<pre class="cmd">${esc(state.skydiveLines.join("\n"))}</pre>`
          : "";
        return `${heard}<p class="voice-state">${esc(stage)}</p>${lines}`;
      }
      return `<p class="voice-examples">Nothing run yet. Instant commands and known templates answer without a model.</p>`;
    }
    if (result.error) return `<p class="error">${esc(result.error)}</p>`;
    const lines = (result.executed && result.executed.length ? result.executed : result.lines) || [];
    const badge = {
      instant: "Instant command",
      routed: result.template ? `Matched template · ${result.template}` : "Matched a template",
      planned: "Planned by model",
      needs_model: "Needs a model",
    }[result.mode] || result.mode;
    const request = `<p class="skydive-request">“${esc(result.text)}”</p>`;
    if (result.mode === "needs_model") {
      const why = result.provider
        ? "the planner returned no command lines"
        : "no model provider is configured on this desk, so it was not planned";
      return `${request}<p class="voice-state">${esc(badge)} — this is not an instant command, and ${esc(why)}.</p>`;
    }
    const understood = result.spoken
      ? `<p class="voice-state">Understood: ${esc(result.spoken)}</p>`
      : "";
    const target = result.device_name ? ` for ${esc(result.device_name)}` : "";
    const count = `${lines.length} command${lines.length === 1 ? "" : "s"}`;
    return `${request}${understood}
      <p class="voice-state">${esc(badge)} · dry run, ${esc(count)} prepared${target}</p>
      <pre class="cmd">${esc(lines.join("\n"))}</pre>`;
  }

  function skydiveCard() {
    const device = (state.overview.devices || [])[0];
    const examples = ["scroll down", "google best pizza in chicago", "press enter", "type hello"];
    return `
      <section class="card voice-hint skydive">
        <div class="voice-hint-head">
          <h3>Skydive</h3>
          <span class="badge">freefall${device ? ` · ${esc(device.name)}` : ""}</span>
        </div>
        <p>Say or type what should happen. Tap <strong>Speak</strong> once and it keeps listening —
           each phrase runs as you finish it. Instant commands and known templates run through the
           freefall engine with no model; anything else goes to the planner. This card is a dry run:
           it prepares command lines and never sends them to a computer.</p>
        <form id="skydive-form">
          <div class="field">
            <label for="skydive-text">What should happen?</label>
            <input id="skydive-text" data-skydive-text type="text" maxlength="2000"
                   autocomplete="off" spellcheck="false" placeholder="scroll down"
                   value="${esc(state.skydiveText)}" />
          </div>
          <div class="desktop-toolbar">
            <button class="btn primary" type="submit"${state.skydiveBusy ? " disabled" : ""}>${state.skydiveBusy ? "Running…" : "Run"}</button>
            <button class="btn${state.skydiveVoiceWanted ? " listening" : ""}" type="button"
                    data-act="skydive-voice"
                    aria-pressed="${state.skydiveVoiceWanted ? "true" : "false"}">${state.skydiveVoiceWanted ? "🎙 Listening…" : "🎙 Speak"}</button>
            <button class="btn" type="button" data-act="skydive-voice-reply"
                    aria-pressed="${state.voiceReply ? "true" : "false"}">${state.voiceReply ? "🔊 Voice replies on" : "🔇 Voice replies off"}</button>
            ${examples.map((text) => `<button class="btn" type="button" data-act="skydive-example"
              data-text="${esc(text)}">${esc(text)}</button>`).join("")}
          </div>
        </form>
        <div data-skydive-result>${skydiveResultMarkup()}</div>
      </section>`;
  }

  // One tap starts a listening mode that stays open: every finished phrase runs,
  // and the mic re-arms once the request and its spoken reply are done. Tapping
  // again ends it. Nothing here needs a second tap per phrase.
  function skydiveVoice() {
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) {
      toast("Voice input is not available in this browser — type it instead.", true);
      return;
    }
    if (state.skydiveVoiceWanted) {
      skydiveVoiceStop();
      return;
    }
    state.skydiveVoiceWanted = true;
    state.skydiveVoiceFailures = 0;
    renderDashboard();
    skydiveListen();
  }

  function skydiveVoiceStop() {
    state.skydiveVoiceWanted = false;
    skydiveVoicePause();
    renderDashboard();
  }

  // Drop the live recognition without changing the operator's intent.
  function skydiveVoicePause() {
    clearTimeout(state.skydiveVoiceTimer);
    state.skydiveVoiceTimer = null;
    const recognition = state.skydiveListening;
    state.skydiveListening = null;
    if (recognition) {
      try {
        recognition.abort();
      } catch (_) {
        /* already stopped */
      }
    }
  }

  // Re-open the mic as soon as nothing is running and the desk has stopped talking.
  function skydiveVoiceResume() {
    if (!state.skydiveVoiceWanted || state.skydiveListening) return;
    if (state.skydiveBusy || state.skydiveSpeaking || state.screen !== "dashboard") return;
    clearTimeout(state.skydiveVoiceTimer);
    state.skydiveVoiceTimer = setTimeout(() => {
      state.skydiveVoiceTimer = null;
      skydiveListen();
    }, 250);
  }

  function skydiveListen() {
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition || !state.skydiveVoiceWanted || state.skydiveListening) return;
    if (state.skydiveBusy || state.skydiveSpeaking) return;
    const recognition = new Recognition();
    recognition.lang = "en-US";
    recognition.interimResults = true;
    recognition.continuous = true;
    recognition.onresult = (event) => {
      state.skydiveVoiceFailures = 0;
      let finalText = "";
      let interimText = "";
      for (let index = event.resultIndex; index < event.results.length; index += 1) {
        const result = event.results[index];
        if (result.isFinal) finalText += result[0].transcript;
        else interimText += result[0].transcript;
      }
      const shown = (finalText || interimText).trim();
      if (shown) {
        state.skydiveText = shown;
        const field = view.querySelector("[data-skydive-text]");
        if (field) field.value = shown;
      }
      const phrase = finalText.trim();
      if (phrase) {
        skydiveVoicePause();
        runSkydive(phrase);
      }
    };
    recognition.onerror = (event) => {
      const code = event.error;
      if (code === "not-allowed" || code === "service-not-allowed") {
        state.skydiveVoiceWanted = false;
        toast("Microphone permission is blocked for this site.", true);
      } else if (code === "audio-capture") {
        state.skydiveVoiceFailures += 1;
        if (state.skydiveVoiceFailures >= 3) {
          state.skydiveVoiceWanted = false;
          toast("No microphone is answering — tap Speak to try again.", true);
        }
      } else if (code !== "no-speech" && code !== "aborted") {
        state.skydiveVoiceFailures += 1;
        if (state.skydiveVoiceFailures >= 5) {
          state.skydiveVoiceWanted = false;
          toast("Voice input keeps stopping — tap Speak to try again.", true);
        }
      }
      if (state.skydiveListening === recognition) state.skydiveListening = null;
      renderDashboard();
    };
    recognition.onend = () => {
      if (state.skydiveListening === recognition) state.skydiveListening = null;
      renderDashboard();
      skydiveVoiceResume();
    };
    state.skydiveListening = recognition;
    renderDashboard();
    try {
      recognition.start();
    } catch (_) {
      state.skydiveListening = null;
      renderDashboard();
      toast("Voice input could not start — try again.", true);
    }
  }

  // One server-sent event frame: "event: name" plus one "data:" line.
  function handleSkydiveEvent(frame) {
    let name = "message";
    let data = "";
    for (const line of frame.split("\n")) {
      if (line.startsWith("event:")) name = line.slice(6).trim();
      else if (line.startsWith("data:")) data += line.slice(5).trim();
    }
    if (!data) return;
    let payload = null;
    try {
      payload = JSON.parse(data);
    } catch (_) {
      return;
    }
    if (name === "heard") {
      state.skydiveHeard = payload.text || "";
    } else if (name === "tier") {
      state.skydiveTier = payload;
      if (payload.spoken) {
        state.skydiveSpoken = payload.spoken;
        voiceSay(payload.spoken);
      }
    } else if (name === "lines") {
      state.skydiveLines = payload.lines || [];
    } else if (name === "done") {
      state.skydiveResult = payload;
      state.skydiveTier = null;
      state.skydiveLines = [];
      if (payload.spoken && payload.spoken !== state.skydiveSpoken) {
        state.skydiveSpoken = payload.spoken;
        voiceSay(payload.spoken);
      }
    } else {
      return;
    }
    renderDashboard();
  }

  async function streamSkydive(request, device) {
    const response = await fetch("/api/skydive/stream", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify({ text: request, device_id: device ? device.id : null }),
    });
    if (!response.ok) {
      let detail = `Request failed (${response.status})`;
      try {
        const data = await response.json();
        if (data && data.detail) detail = data.detail;
      } catch (_) {
        /* keep the status line */
      }
      throw new Error(detail);
    }
    if (!response.body) throw new Error("Streaming is not available in this browser");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let cut = buffer.indexOf("\n\n");
      while (cut >= 0) {
        handleSkydiveEvent(buffer.slice(0, cut));
        buffer = buffer.slice(cut + 2);
        cut = buffer.indexOf("\n\n");
      }
    }
  }

  async function runSkydive(text) {
    const request = String(text || "").trim();
    if (!request) {
      toast("Type what should happen first", true);
      return;
    }
    if (state.skydiveBusy) return;
    skydiveVoicePause(); // the mic stays shut while this request runs
    const device = (state.overview.devices || [])[0];
    state.skydiveText = request;
    state.skydiveBusy = true;
    state.skydiveHeard = request;
    state.skydiveSpoken = "";
    state.skydiveTier = null;
    state.skydiveLines = [];
    state.skydiveResult = null;
    renderDashboard();
    try {
      await streamSkydive(request, device);
      state.skydiveText = "";
    } catch (error) {
      state.skydiveResult = {
        mode: "error", text: request, error: error.message, lines: [], executed: [],
      };
    } finally {
      state.skydiveBusy = false;
      renderDashboard();
      skydiveVoiceResume(); // listening mode picks the next phrase up by itself
    }
  }

  function availabilityNote() {
    const overview = state.overview || {};
    const fleet = state.fleet || {};
    const desktopOff = overview.desktop_relay === false;
    const fleetOff = fleet.available === false;
    if (!desktopOff && !fleetOff) return "";
    let message = "";
    if (desktopOff && fleetOff) {
      message = fleet.message
        || "Live desktop and the SSH fleet require the persistent hub on a tailnet host.";
    } else if (fleetOff) {
      message = fleet.message || "The SSH fleet is not available on this desk.";
    } else {
      message = "Control desktop needs the persistent hub with WTP_REMOTE_DESKTOP=1. "
        + "This desk is not mounting the live desktop relay.";
    }
    return `<p class="notice availability-note">${esc(message)}</p>`;
  }

  function fleetStatus(name) {
    if (state.fleet && state.fleet.available === false) {
      return { key: "bad", label: "Unavailable" };
    }
    if (state.fleetBusy[name]) return { key: "testing", label: "Testing" };
    const probe = state.fleetProbes[name];
    if (!probe) return { key: "", label: "Untested" };
    if (probe.status === "success") return { key: "online", label: "Reachable" };
    return { key: "bad", label: "Unreachable" };
  }

  function fleetCard(host) {
    const status = fleetStatus(host.name);
    const system = SYSTEM_LABELS[host.system] || host.system;
    const busy = Boolean(state.fleetBusy[host.name]);
    const available = Boolean(state.fleet && state.fleet.available);
    const probe = state.fleetProbes[host.name];
    const detail = probe && probe.status !== "success" && probe.error
      ? `<p class="fleet-error">${esc(probe.error)}</p>`
      : probe && probe.output
        ? `<p class="fleet-ok">${esc(probe.output)}</p>`
        : "";
    return `
      <article class="card device fleet-card" data-fleet-card="${esc(host.name)}">
        <div class="device-head">
          <div>
            <h3 class="device-name">${esc(host.name)}</h3>
            <p class="device-meta">
              <span class="badge">${esc(system)}</span>
              ${host.active ? `<span class="badge demo">Active</span>` : ""}
            </p>
          </div>
          <span class="state ${status.key}">
            <span class="dot"></span>${esc(status.label)}
          </span>
        </div>
        <p class="fleet-meta">${esc(host.user)}@${esc(host.address)}:${esc(host.port)}</p>
        ${detail}
        <div class="actions">
          <button class="btn" type="button" data-act="fleet-test" data-fleet="${esc(host.name)}"
                  ${!available || busy ? "disabled" : ""}>Test</button>
          <button class="btn primary" type="button" data-act="fleet-terminal" data-fleet="${esc(host.name)}"
                  ${!available ? "disabled" : ""}>Open Terminal</button>
        </div>
      </article>`;
  }

  function fleetSection() {
    const fleet = state.fleet || { computers: [], available: false };
    const computers = fleet.computers || [];
    const markup = computers.length
      ? computers.map(fleetCard).join("")
      : `<div class="card empty">${fleet.available
        ? "No computers in the shared registry yet."
        : "The SSH fleet is listed here when this desk can read computers.json."}</div>`;
    return `
      <section>
        <div class="section-head">
          <h2>SSH Fleet</h2>
          <button class="link-btn" type="button" data-act="fleet-terminal"
                  ${fleet.available && computers.length ? "" : "disabled"}>Open Terminal</button>
        </div>
        <div class="devices">${markup}</div>
      </section>`;
  }

  function renderDashboard() {
    if (!state.overview || state.screen !== "dashboard") return;
    const { devices, commands } = state.overview;
    const focused = document.activeElement;
    const focusKey = focused && focused.dataset && focused.dataset.draftFor;
    const skydiveFocus = focused && focused.dataset && focused.dataset.skydiveText !== undefined;
    const skydiveCaret = skydiveFocus ? focused.selectionStart : null;

    const deviceMarkup = devices.length
      ? devices.map(deviceCard).join("")
      : `<div class="card empty">No computers yet. Pair one below and it will appear here.</div>`;

    const activityMarkup = commands.length
      ? commands.map(activityRow).join("")
      : `<div class="card empty">Nothing sent yet. Pick a computer above and tap an action.</div>`;

    view.innerHTML = `
      ${availabilityNote()}
      <section class="card voice-hint">
        <div class="voice-hint-head">
          <h3>Voice control</h3>
          <button class="link-btn" type="button" data-act="profile">Preset info</button>
        </div>
        <p>Open <strong>Control desktop</strong> and tap <strong>Speak</strong> once — it keeps
           listening, so each thing you say runs without another tap. Say what you want in your
           own words — no commands to memorise.</p>
        <p class="voice-examples">“click 640 360” · “double click” · “type my email” ·
           “press enter” · “scroll down” · “fill my details” · “solve the captcha”</p>
      </section>
      ${skydiveCard()}
      <section>
        <div class="section-head">
          <h2>Computers</h2>
          <button class="link-btn" type="button" data-act="pair">+ Pair a computer</button>
        </div>
        <div class="devices">${deviceMarkup}</div>
      </section>
      ${fleetSection()}
      <section>
        <div class="section-head"><h2>Activity</h2></div>
        <div class="card activity">${activityMarkup}</div>
      </section>
    `;

    if (focusKey) {
      const restored = view.querySelector(`[data-draft-for="${focusKey}"]`);
      if (restored) {
        restored.focus();
        const length = restored.value.length;
        try {
          restored.setSelectionRange(length, length);
        } catch (_) {
          /* number inputs ignore selection */
        }
      }
    }

    if (skydiveFocus) {
      const restored = view.querySelector("[data-skydive-text]");
      if (restored) {
        restored.focus();
        const caret = skydiveCaret ?? restored.value.length;
        try {
          restored.setSelectionRange(caret, caret);
        } catch (_) {
          /* ignore */
        }
      }
    }
  }

  function terminalHosts() {
    return (state.fleet && state.fleet.computers) || [];
  }

  function selectedTerminalHost() {
    const hosts = terminalHosts();
    if (!hosts.length) return null;
    if (!state.terminalHost) return hosts[0];
    return hosts.find((host) => host.name === state.terminalHost) || null;
  }

  function formatTerminalEntry(entry) {
    const stamp = entry.seconds != null ? ` · ${entry.seconds}s` : "";
    const code = entry.code != null ? `exit ${entry.code}` : (entry.status || "");
    const stdout = entry.stdout ? `\n${entry.stdout}` : "";
    const stderr = entry.stderr ? `\n${entry.stderr}` : "";
    const error = entry.error && !entry.stderr ? `\n${entry.error}` : "";
    return `$ ${entry.command}\n[${entry.name}] ${code}${stamp}${stdout}${stderr}${error}`;
  }

  function terminalOutputText() {
    if (!state.terminalLog.length) return "Commands you run will show stdout, stderr, and the exit code here.";
    return state.terminalLog.map(formatTerminalEntry).join("\n\n");
  }

  function renderTerminal() {
    if (state.screen !== "terminal") return;
    const host = selectedTerminalHost();
    if (host) state.terminalHost = host.name;
    const missing = Boolean(state.terminalHost) && !host;
    const options = terminalHosts().map((item) => {
      const selected = host && item.name === host.name ? " selected" : "";
      const system = SYSTEM_LABELS[item.system] || item.system;
      return `<option value="${esc(item.name)}"${selected}>${esc(item.name)} · ${esc(system)}</option>`;
    }).join("");
    const hint = host
      ? `${host.user}@${host.address}:${host.port}`
      : missing
        ? `${state.terminalHost} is no longer in the fleet registry. Pick another computer.`
        : "No fleet computer is selected.";
    const shellHint = host && host.system === "windows"
      ? "Windows commands run in PowerShell. Quote paths that contain spaces."
      : host && host.system === "android"
        ? "Termux uses bash on port 8022."
        : "Commands run over the multiplexed SSH session.";
    const placeholder = host && host.system === "windows"
      ? "Get-Date"
      : host && host.system === "android"
        ? "id"
        : "uname -a";
    view.innerHTML = `
      <section class="card terminal-panel">
        <div class="desktop-toolbar">
          <button class="btn ghost" type="button" data-act="terminal-back">Back</button>
          <strong>SSH / Terminal</strong>
        </div>
        <div class="field">
          <label for="terminal-host">Fleet computer</label>
          <select id="terminal-host" data-terminal-host>${options}</select>
        </div>
        <p class="hint">${esc(hint)}</p>
        <p class="hint">${esc(shellHint)}</p>
        <pre class="terminal-output" id="terminal-output">${esc(terminalOutputText())}</pre>
        <form id="terminal-form" class="terminal-form" novalidate>
          <input id="terminal-command" data-terminal-command type="text" maxlength="4000"
                 autocomplete="off" spellcheck="false" placeholder="${esc(placeholder)}"
                 value="${esc(state.terminalDraft)}" ${state.terminalBusy || !host ? "disabled" : ""} />
          <button class="btn primary" type="submit" ${state.terminalBusy || !host ? "disabled" : ""}>
            ${state.terminalBusy ? "Running…" : "Run"}
          </button>
        </form>
        <div class="actions">
          <button class="btn" type="button" data-act="terminal-clear">Clear</button>
          <button class="btn" type="button" data-act="terminal-copy">Copy output</button>
        </div>
      </section>`;
    const field = document.getElementById("terminal-command");
    if (field && !state.terminalBusy) {
      field.focus();
      const length = field.value.length;
      try { field.setSelectionRange(length, length); } catch (_) { /* ignore */ }
    }
    const output = document.getElementById("terminal-output");
    if (output) output.scrollTop = output.scrollHeight;
  }

  function openTerminal(name) {
    stopPolling();
    skydiveVoiceStop();
    state.screen = "terminal";
    if (name) state.terminalHost = name;
    const host = selectedTerminalHost();
    subtitle.textContent = host ? `Terminal · ${host.name}` : "SSH / Terminal";
    renderTerminal();
  }

  async function probeFleet(name) {
    if (!name || state.fleetBusy[name]) return;
    const generation = state.sessionGen;
    state.fleetBusy[name] = true;
    if (state.screen === "dashboard") renderDashboard();
    try {
      const result = await api("/api/fleet/test", { method: "POST", body: { name } });
      if (generation !== state.sessionGen) return;
      state.fleetProbes[name] = result;
      if (result.status === "unavailable") {
        toast(result.message || "SSH fleet is unavailable", true);
      } else if (result.status === "success") {
        toast(result.output || `${name} is reachable`);
      } else {
        toast(result.error || `${name} did not answer`, true);
      }
    } catch (error) {
      if (generation !== state.sessionGen) return;
      state.fleetProbes[name] = { status: "failed", error: error.message };
      toast(error.message, true);
    } finally {
      if (generation === state.sessionGen) {
        state.fleetBusy[name] = false;
        if (state.screen === "dashboard") renderDashboard();
      }
    }
  }

  async function runTerminalCommand(command) {
    const host = selectedTerminalHost();
    const text = String(command || "").trim();
    if (!host || !text || state.terminalBusy) {
      if (!host && state.terminalHost) {
        toast("That fleet computer is no longer in the registry. Pick another.", true);
        renderTerminal();
      }
      return;
    }
    const history = state.terminalHistory[host.name] || [];
    if (history[history.length - 1] !== text) history.push(text);
    state.terminalHistory[host.name] = history.slice(-50);
    state.terminalCursor[host.name] = state.terminalHistory[host.name].length;
    state.terminalDraft = "";
    state.terminalBusy = true;
    const generation = state.sessionGen;
    renderTerminal();
    try {
      const result = await api("/api/fleet/run", {
        method: "POST",
        body: { name: host.name, command: text },
      });
      if (generation !== state.sessionGen) return;
      state.terminalLog.push({
        name: host.name,
        command: text,
        status: result.status,
        stdout: result.stdout || "",
        stderr: result.stderr || "",
        code: result.code,
        seconds: result.seconds,
        error: result.error || result.message || "",
      });
    } catch (error) {
      if (generation !== state.sessionGen) return;
      state.terminalLog.push({
        name: host.name,
        command: text,
        status: "failed",
        stdout: "",
        stderr: "",
        error: error.message,
      });
    } finally {
      if (generation === state.sessionGen) {
        state.terminalBusy = false;
        renderTerminal();
      }
    }
  }

  // ---------- actions ----------
  function confirmSheet(title, message, confirmLabel) {
    return new Promise((resolve) => {
      state.modalOpen = true;
      modalRoot.innerHTML = `
        <div class="scrim" data-scrim="1">
          <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="confirm-title">
            <div class="sheet-head"><h2 id="confirm-title">${esc(title)}</h2></div>
            <p>${esc(message)}</p>
            <div class="sheet-actions">
              <button class="btn primary block" type="button" data-confirm="yes">${esc(confirmLabel)}</button>
              <button class="btn block" type="button" data-confirm="no">Cancel</button>
            </div>
          </div>
        </div>`;
      const finish = (answer) => {
        state.modalOpen = false;
        modalRoot.innerHTML = "";
        modalRoot.onclick = null;
        resolve(answer);
      };
      modalRoot.onclick = (event) => {
        const choice = event.target.closest("[data-confirm]");
        if (choice) finish(choice.dataset.confirm === "yes");
        else if (event.target.matches("[data-scrim]")) finish(false);
      };
    });
  }

  function pairingSheet() {
    state.modalOpen = true;
    modalRoot.innerHTML = `
      <div class="scrim" data-scrim="1">
        <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="pair-title">
          <div class="sheet-head">
            <h2 id="pair-title">Pair a computer</h2>
            <button class="btn ghost" type="button" data-close="1">Close</button>
          </div>
          <p>Choose what kind of computer this is. It decides which actions the phone may ask it for.</p>
          <div class="field">
            <label for="pair-target">Computer type</label>
            <select id="pair-target">
              ${TARGET_OPTIONS.map(([value, label]) => `<option value="${esc(value)}">${esc(label)}</option>`).join("")}
            </select>
          </div>
          <div class="field">
            <label for="pair-name">Name</label>
            <input id="pair-name" type="text" maxlength="60" placeholder="Studio PC" value="Studio PC" />
          </div>
          <div id="pair-body"></div>
          <div class="sheet-actions">
            <button class="btn primary block" type="button" id="pair-create">Create pairing code</button>
          </div>
        </div>
      </div>`;

    const close = () => {
      state.modalOpen = false;
      modalRoot.innerHTML = "";
      modalRoot.onclick = null;
    };

    modalRoot.onclick = async (event) => {
      if (event.target.closest("[data-close]") || event.target.matches("[data-scrim]")) {
        close();
        return;
      }
      if (!event.target.closest("#pair-create")) return;

      const target = document.getElementById("pair-target").value;
      const name = document.getElementById("pair-name").value.trim() || "Studio computer";
      const button = document.getElementById("pair-create");
      button.disabled = true;
      try {
        const pairing = await api("/api/pairings", { method: "POST", body: { name, target } });
        const origin = window.location.origin;
        const command = `wtp-remote-agent --hub ${origin} --code ${pairing.code} --name "${name}"`;
        document.getElementById("pair-body").innerHTML = `
          <div class="code-box">
            <span class="code" id="pair-code">${esc(pairing.code)}</span>
            <button class="btn ghost" type="button" id="copy-code">Copy</button>
          </div>
          <p>On that computer, run this from your WTP Operator install. The code works once, for 15 minutes.</p>
          <pre class="cmd" id="pair-cmd">${esc(command)}</pre>
          <div class="sheet-actions">
            <button class="btn block" type="button" id="copy-cmd">Copy the command</button>
          </div>`;
        document.getElementById("copy-code").addEventListener("click", () => copy(pairing.code));
        document.getElementById("copy-cmd").addEventListener("click", () => copy(command));
        button.textContent = "Create another code";
        button.disabled = false;
      } catch (error) {
        button.disabled = false;
        toast(error.message, true);
      }
    };
  }

  async function profileSheet() {
    state.modalOpen = true;
    modalRoot.innerHTML = `
      <div class="scrim" data-scrim="1">
        <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="profile-title">
          <div class="sheet-head">
            <h2 id="profile-title">Preset info</h2>
            <button class="btn ghost" type="button" data-close="1">Close</button>
          </div>
          <p>Saved on this desk. When you say “fill my email” or “fill my details”, the
             computer types these into the form you have focused.</p>
          <form id="profile-form" class="profile-grid" novalidate>
            ${PROFILE_FIELDS.map(([key, label, type]) => `
              <div class="field">
                <label for="profile-${key}">${esc(label)}</label>
                <input id="profile-${key}" data-profile="${esc(key)}" type="${esc(type)}"
                       maxlength="200" autocomplete="off" spellcheck="false" />
              </div>`).join("")}
          </form>
          <div id="profile-status"></div>
          <div class="sheet-actions">
            <button class="btn primary block" type="button" id="profile-save">Save preset info</button>
          </div>
        </div>
      </div>`;

    const close = () => {
      state.modalOpen = false;
      modalRoot.innerHTML = "";
      modalRoot.onclick = null;
    };
    const inputs = [...modalRoot.querySelectorAll("[data-profile]")];
    const status = document.getElementById("profile-status");
    const save = document.getElementById("profile-save");
    save.disabled = true;
    for (const input of inputs) input.disabled = true;

    modalRoot.onclick = async (event) => {
      if (event.target.closest("[data-close]") || event.target.matches("[data-scrim]")) {
        close();
        return;
      }
      if (event.target.closest("#profile-save")) {
        save.disabled = true;
        status.textContent = "Saving…";
        const fields = {};
        for (const input of inputs) {
          const value = input.value.trim();
          if (value) fields[input.dataset.profile] = value;
        }
        try {
          const result = await api("/api/profile", { method: "PUT", body: { fields } });
          for (const input of inputs) input.value = (result.fields || {})[input.dataset.profile] || "";
          status.textContent = "Saved. The next fill command uses these details.";
          toast("Preset info saved");
        } catch (error) {
          status.innerHTML = `<p class="error">${esc(error.message)}</p>`;
        } finally {
          save.disabled = false;
        }
      }
    };

    try {
      const saved = await api("/api/profile");
      const fields = (saved && saved.fields) || {};
      for (const input of inputs) input.value = fields[input.dataset.profile] || "";
    } catch (error) {
      status.innerHTML = `<p class="error">${esc(error.message)}</p>`;
    } finally {
      save.disabled = false;
      for (const input of inputs) input.disabled = false;
    }
  }
  window.openProfileSheet = profileSheet;

  async function copy(text) {
    try {
      await navigator.clipboard.writeText(text);
      toast("Copied");
    } catch (_) {
      const area = document.createElement("textarea");
      area.value = text;
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      try {
        document.execCommand("copy");
        toast("Copied");
      } catch (_) {
        toast("Copy failed — select the text instead", true);
      }
      area.remove();
    }
  }

  async function sendAction(deviceId, actionKey, draftId) {
    const device = (state.overview.devices || []).find((item) => item.id === deviceId);
    const action = device && device.actions.find((item) => item.key === actionKey);
    if (!device || !action) return;

    if (action.confirm) {
      const ok = await confirmSheet(
        `${action.label}?`,
        `This will run "${action.label}" on ${device.name}.`,
        action.label,
      );
      if (!ok) return;
    }

    try {
      await api("/api/commands", {
        method: "POST",
        body: { device_id: deviceId, action: actionKey, draft_id: draftId ?? null },
      });
      toast(`Sent to ${device.name}`);
      await refresh();
    } catch (error) {
      toast(error.message, true);
    }
  }

  // ---------- events ----------
  view.addEventListener("click", async (event) => {
    const trigger = event.target.closest("[data-act]");
    if (!trigger) return;
    const act = trigger.dataset.act;
    const deviceId = trigger.dataset.device;

    if (act === "desktop") {
      stopPolling();
      skydiveVoiceStop();
      state.screen = "desktop";
      subtitle.textContent = trigger.dataset.name;
      state.closeDesktop = window.openDesktop(view, deviceId, () => {
        state.closeDesktop = null;
        openDashboard();
      });
      return;
    }

    if (act === "fleet-test") {
      await probeFleet(trigger.dataset.fleet);
      return;
    }

    if (act === "fleet-terminal") {
      openTerminal(trigger.dataset.fleet || "");
      return;
    }

    if (act === "terminal-back") {
      openDashboard();
      return;
    }

    if (act === "terminal-clear") {
      state.terminalLog = [];
      renderTerminal();
      return;
    }

    if (act === "terminal-copy") {
      await copy(terminalOutputText());
      return;
    }

    if (act === "pair") {
      pairingSheet();
      return;
    }

    if (act === "profile") {
      profileSheet();
      return;
    }

    if (act === "skydive-example") {
      await runSkydive(trigger.dataset.text);
      return;
    }

    if (act === "skydive-voice") {
      skydiveVoice();
      return;
    }

    if (act === "skydive-voice-reply") {
      state.voiceReply = !state.voiceReply;
      try {
        window.localStorage.setItem("wtp-voice-reply", state.voiceReply ? "on" : "off");
      } catch (_) {
        /* the toggle still works for this visit */
      }
      if (!state.voiceReply) {
        try {
          window.speechSynthesis?.cancel();
        } catch (_) {
          /* nothing to stop */
        }
      }
      renderDashboard();
      return;
    }

    if (act === "send") {
      await sendAction(deviceId, trigger.dataset.action, null);
      return;
    }

    if (act === "send-draft") {
      const input = view.querySelector(`[data-draft-for="${deviceId}"]`);
      const raw = input ? input.value.trim() : "";
      const draftId = Number.parseInt(raw, 10);
      if (!Number.isInteger(draftId) || draftId <= 0) {
        toast("Enter the draft's post ID first", true);
        if (input) input.focus();
        return;
      }
      await sendAction(deviceId, trigger.dataset.action, draftId);
      return;
    }

    if (act === "remove") {
      const name = trigger.dataset.name || "this computer";
      const ok = await confirmSheet(
        "Remove computer?",
        `${name} will stop accepting requests from this desk. You can pair it again later.`,
        "Remove it",
      );
      if (!ok) return;
      try {
        await api(`/api/devices/${deviceId}`, { method: "DELETE" });
        toast("Removed");
        await refresh();
      } catch (error) {
        toast(error.message, true);
      }
    }
  });

  view.addEventListener("submit", (event) => {
    if (event.target.id === "terminal-form") {
      event.preventDefault();
      const field = view.querySelector("[data-terminal-command]");
      runTerminalCommand(field ? field.value : "");
      return;
    }
    if (event.target.id !== "skydive-form") return;
    event.preventDefault();
    const field = view.querySelector("[data-skydive-text]");
    runSkydive(field ? field.value : "");
  });

  view.addEventListener("input", (event) => {
    const input = event.target.closest("[data-draft-for]");
    if (input) state.drafts[input.dataset.draftFor] = input.value;
    const skydive = event.target.closest("[data-skydive-text]");
    if (skydive) state.skydiveText = skydive.value;
    const terminal = event.target.closest("[data-terminal-command]");
    if (terminal) state.terminalDraft = terminal.value;
  });

  view.addEventListener("change", (event) => {
    const select = event.target.closest("[data-terminal-host]");
    if (!select) return;
    state.terminalHost = select.value;
    const host = selectedTerminalHost();
    subtitle.textContent = host ? `Terminal · ${host.name}` : "SSH / Terminal";
    renderTerminal();
  });

  view.addEventListener("keydown", (event) => {
    const field = event.target.closest("[data-terminal-command]");
    if (!field || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) return;
    const host = selectedTerminalHost();
    if (!host) return;
    const history = state.terminalHistory[host.name] || [];
    if (!history.length) return;
    event.preventDefault();
    let cursor = state.terminalCursor[host.name];
    if (cursor == null) cursor = history.length;
    if (event.key === "ArrowUp") cursor = Math.max(0, cursor - 1);
    else cursor = Math.min(history.length, cursor + 1);
    state.terminalCursor[host.name] = cursor;
    state.terminalDraft = cursor === history.length ? "" : history[cursor];
    field.value = state.terminalDraft;
  });

  logoutBtn.addEventListener("click", async () => {
    stopPolling();
    skydiveVoiceStop();
    state.closeDesktop?.();
    state.closeDesktop = null;
    state.sessionGen += 1;
    state.terminalBusy = false;
    try {
      await api("/api/logout", { method: "POST" });
    } catch (_) {
      /* signing out locally is enough */
    }
    state.overview = null;
    state.fleet = null;
    state.terminalLog = [];
    showLogin();
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && state.screen === "dashboard") refresh();
  });

  // ---------- boot ----------
  (async function boot() {
    try {
      state.session = await api("/api/session");
    } catch (_) {
      view.innerHTML = `<div class="card empty">The desk is not answering. Check that the service is running.</div>`;
      return;
    }
    if (!state.session.configured) showSetup();
    else if (!state.session.authenticated) showLogin();
    else openDashboard();
  })();
})();

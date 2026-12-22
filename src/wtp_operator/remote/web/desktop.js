window.openDesktop = (view, deviceId, back) => {
  "use strict";
  view.innerHTML = `
    <section class="card desktop-panel">
      <div class="desktop-sticky">
        <div class="desktop-toolbar">
          <button type="button" class="btn" data-back>Computers</button>
          <label>Display <select data-display disabled></select></label>
          <button type="button" class="btn" data-connect hidden>Reconnect</button>
        </div>
        <div class="audio-bar">
          <button class="audio-toggle" type="button" data-audio-toggle aria-pressed="false">
            <span data-audio-icon aria-hidden="true">🔇</span>
            <span data-audio-label>Tap to hear</span>
          </button>
          <div class="audio-meter" role="meter" aria-label="Studio audio level"
               aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">
            <span class="audio-fill" data-audio-fill></span>
            <span class="audio-peak" data-audio-peak></span>
          </div>
          <span class="audio-state" data-audio-state>Waiting</span>
        </div>
      </div>
      <p role="status" data-status>Connecting to Windows…</p>
      <canvas data-screen tabindex="0" aria-label="Windows desktop. Focus to send keyboard input." hidden></canvas>
      <details data-controls hidden>
        <summary>Mouse and keyboard</summary>
        <div class="desktop-toolbar">
        <label>Touch <select data-touch>
          <option value="left">Click and drag</option>
          <option value="right">Right-click</option>
          <option value="scroll">Scroll</option>
        </select></label>
        <button type="button" class="btn" data-mod="ControlLeft" aria-pressed="false">Ctrl</button>
        <button type="button" class="btn" data-mod="AltLeft" aria-pressed="false">Alt</button>
        <button type="button" class="btn" data-mod="ShiftLeft" aria-pressed="false">Shift</button>
        <button type="button" class="btn" data-mod="MetaLeft" aria-pressed="false">Win</button>
        <button type="button" class="btn" data-key="Escape">Esc</button>
        <button type="button" class="btn" data-key="Tab">Tab</button>
        <button type="button" class="btn" data-key="Enter">Enter</button>
        <button type="button" class="btn" data-key="Backspace">Backspace</button>
        <select data-shortcut aria-label="Keyboard shortcut">
          <option value="">More keys…</option>
          <option value="ControlLeft KeyC">Ctrl+C · Copy</option>
          <option value="ControlLeft KeyV">Ctrl+V · Paste</option>
          <option value="ControlLeft KeyZ">Ctrl+Z · Undo</option>
          <option value="ControlLeft KeyS">Ctrl+S · Save</option>
          <option value="AltLeft Tab">Alt+Tab · Switch apps</option>
          <option value="AltLeft F4">Alt+F4 · Close window</option>
          <option value="ArrowUp">Up arrow</option>
          <option value="ArrowDown">Down arrow</option>
          <option value="ArrowLeft">Left arrow</option>
          <option value="ArrowRight">Right arrow</option>
          <option value="Delete">Delete</option>
        </select>
        </div>
        <form data-dictate>
          <label for="literal">Click a text field on the laptop first</label>
          <textarea id="literal" maxlength="2000" rows="2" placeholder="Text to insert, word for word" required></textarea>
          <button class="btn" type="submit" data-insert disabled>Insert text only</button>
        </form>
      </details>
    </section>
    <section class="card desktop-command">
      <div class="voice-bar">
        <button type="button" class="btn primary" data-voice aria-pressed="false" disabled>🎙 Speak</button>
        <button type="button" class="btn" data-fill disabled>Fill my details</button>
        <button type="button" class="btn" data-captcha disabled>Solve captcha</button>
        <span class="voice-state" data-voice-state>Tap Speak once, then keep talking</span>
      </div>
      <p class="voice-examples">“click 640 360” · “double click” · “type my email” ·
         “press enter” · “scroll down” · “fill my details” · “solve the captcha”</p>
      <form data-form>
        <label for="desktop-text">What should the laptop do?</label>
        <textarea id="desktop-text" maxlength="2000" rows="2" required
                  placeholder="Type or dictate a command"></textarea>
        <div class="desktop-toolbar">
          <button type="submit" class="btn primary" data-send disabled>Run command</button>
          <button type="button" class="btn" data-stop disabled>Stop</button>
          <button type="button" class="btn" data-ram disabled>Free up RAM</button>
        </div>
      </form>
      <output data-result aria-live="polite"></output>
      <div class="desktop-approval" data-approval hidden>
        <strong data-question></strong>
        <div class="desktop-toolbar">
          <button type="button" class="btn primary" data-answer="yes">Approve</button>
          <button type="button" class="btn" data-answer="no">Decline</button>
        </div>
      </div>
      <details class="beta-panel">
        <summary>Beta testing</summary>
        <label for="project">Registered project</label>
        <input id="project" value="chatscream" maxlength="64" spellcheck="false" autocapitalize="off" />
        <div class="desktop-toolbar">
          <button type="button" class="btn" data-beta="beta test">Test live site</button>
          <button type="button" class="btn" data-beta="report on">Report</button>
          <button type="button" class="btn" data-beta="fix">Fix and retest</button>
          <button type="button" class="btn" data-beta="retest">Test checkout</button>
        </div>
        <form data-notes>
          <label for="issue">Flag a problem while testing</label>
          <textarea id="issue" maxlength="2000" rows="2" required
                    placeholder="Where it happened, what you saw, what you expected"></textarea>
          <div class="desktop-toolbar">
            <button type="submit" class="btn" disabled>Save note</button>
            <output data-note-status aria-live="polite"></output>
          </div>
        </form>
      </details>
    </section>`;

  const pick = (selector) => view.querySelector(selector);
  const screen = pick("[data-screen]");
  const context = screen.getContext("2d");
  const display = pick("[data-display]");
  const touch = pick("[data-touch]");
  const controls = pick("[data-controls]");
  const shortcut = pick("[data-shortcut]");
  const reconnect = pick("[data-connect]");
  const input = pick("#desktop-text");
  const literal = pick("#literal");
  const issue = pick("#issue");
  const noteStatus = pick("[data-note-status]");
  const project = pick("#project");
  const actions = [...view.querySelectorAll(
    "[data-beta], [data-ram], [data-insert], [data-voice], [data-fill], [data-captcha]"
  )];
  const submit = pick("[data-send]");
  const stop = pick("[data-stop]");
  const voiceButton = pick("[data-voice]");
  const fillButton = pick("[data-fill]");
  const captchaButton = pick("[data-captcha]");
  const voiceState = pick("[data-voice-state]");
  const status = pick("[data-status]");
  const approval = pick("[data-approval]");
  const result = pick("[data-result]");
  const modifiers = [...view.querySelectorAll("[data-mod]")];
  const audioToggle = pick("[data-audio-toggle]");
  const audioIcon = pick("[data-audio-icon]");
  const audioLabel = pick("[data-audio-label]");
  const audioState = pick("[data-audio-state]");
  const audioMeter = pick(".audio-meter");
  const audioFill = pick("[data-audio-fill]");
  const audioPeak = pick("[data-audio-peak]");
  const lifecycle = new AbortController();
  let socket, pointer, pendingApproval, lastMove = 0;
  let ready = false, running = false, decoding = false, generation = 0, shownDisplay = 0;
  let audio = null, audioLevel = 0, audioHigh = 0, meterTimer = null;

  function send(event) {
    if (socket?.readyState !== WebSocket.OPEN) return false;
    socket.send(JSON.stringify(event));
    return true;
  }

  function resetInput() {
    send({ type: "release" });
    pointer = null;
    for (const button of modifiers) button.setAttribute("aria-pressed", "false");
  }

  function updateControls() {
    submit.disabled = !ready || running;
    for (const button of actions) button.disabled = !ready || running;
    pick("[data-notes] button").disabled = !ready || issue.readOnly;
    stop.disabled = !running;
    controls.querySelectorAll("button").forEach((button) => { button.disabled = !ready || running; });
    shortcut.disabled = running;
  }

  function clearFrame() {
    generation += 1;
    screen.hidden = true;
    context.clearRect(0, 0, screen.width, screen.height);
  }

  function handleStatus(event) {
    const hasDisplay = event.status === "ready";
    if (display.options.length !== event.displays) {
      display.replaceChildren(...Array.from({ length: event.displays }, (_, index) => {
        return new Option(`Display ${index + 1}`, index);
      }));
    }
    if (!hasDisplay || event.display !== shownDisplay) clearFrame();
    shownDisplay = event.display;
    display.value = String(shownDisplay);
    display.disabled = !hasDisplay || event.displays < 2;
    ready = hasDisplay;
    controls.hidden = !hasDisplay;
    status.textContent = ({
      ready: "Desktop connected",
      locked: "Windows is locked or the active desktop is unavailable.",
      unavailable: "Windows could not capture the desktop.",
    })[event.status];
    updateControls();
  }

  function handleFrame(buffer) {
    if (decoding || !ready) return;
    decoding = true;
    const frameGeneration = generation;
    const image = new Image();
    const url = URL.createObjectURL(new Blob([buffer], { type: "image/jpeg" }));
    const done = () => {
      URL.revokeObjectURL(url);
      decoding = false;
    };
    image.onload = () => {
      if (ready && generation === frameGeneration) {
        if (screen.width !== image.naturalWidth) screen.width = image.naturalWidth;
        if (screen.height !== image.naturalHeight) screen.height = image.naturalHeight;
        context.drawImage(image, 0, 0);
        screen.hidden = false;
      }
      done();
    };
    image.onerror = done;
    image.src = url;
  }

  // ---------- studio audio ----------
  function ensureAudio() {
    if (audio) return audio;
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    const context = new Ctx();
    const gain = context.createGain();
    gain.connect(context.destination);
    audio = { context, gain, next: 0, muted: false };
    return audio;
  }

  function renderAudio() {
    if (!audio) {
      audioIcon.textContent = "🔇";
      audioLabel.textContent = "No sound support";
      audioToggle.setAttribute("aria-pressed", "false");
      return;
    }
    const playing = audio.context.state === "running" && !audio.muted;
    audioIcon.textContent = playing ? "🔊" : "🔇";
    audioLabel.textContent = audio.context.state !== "running"
      ? "Tap to hear"
      : (audio.muted ? "Muted" : "Sound on");
    audioToggle.setAttribute("aria-pressed", String(playing));
  }

  function paintMeter() {
    const shown = Math.min(1, Math.pow(audioLevel, 0.55));
    audioFill.style.width = `${(shown * 100).toFixed(1)}%`;
    audioPeak.style.left = `${(Math.min(1, Math.pow(audioHigh, 0.55)) * 100).toFixed(1)}%`;
    audioMeter.setAttribute("aria-valuenow", String(Math.round(shown * 100)));
  }

  function startMeter() {
    if (meterTimer) return;
    meterTimer = setInterval(() => {
      audioLevel *= 0.9;
      audioHigh *= 0.94;
      paintMeter();
    }, 80);
  }

  function stopMeter() {
    clearInterval(meterTimer);
    meterTimer = null;
    audioLevel = audioHigh = 0;
    paintMeter();
  }

  function handleAudio(buffer) {
    const header = new DataView(buffer);
    const rate = header.getUint32(4, true) || 16000;
    const samples = new Int16Array(buffer, 8, Math.floor((buffer.byteLength - 8) / 2));
    if (!samples.length) return;
    let energy = 0;
    let peak = 0;
    for (let index = 0; index < samples.length; index += 1) {
      const sample = samples[index];
      energy += sample * sample;
      const size = Math.abs(sample);
      if (size > peak) peak = size;
    }
    audioLevel = Math.max(Math.sqrt(energy / samples.length) / 32768, audioLevel);
    audioHigh = Math.max(peak / 32768, audioHigh);
    audioState.textContent = "Live";
    paintMeter();
    if (!audio || audio.muted || audio.context.state !== "running") return;
    const context = audio.context;
    const frame = context.createBuffer(1, samples.length, rate);
    const channel = frame.getChannelData(0);
    for (let index = 0; index < samples.length; index += 1) {
      channel[index] = samples[index] / 32768;
    }
    const source = context.createBufferSource();
    source.buffer = frame;
    source.connect(audio.gain);
    const now = context.currentTime;
    if (audio.next < now + 0.05 || audio.next > now + 0.5) audio.next = now + 0.12;
    source.start(audio.next);
    audio.next += frame.duration;
  }

  audioToggle.addEventListener("click", async () => {
    const engine = ensureAudio();
    if (!engine) return;
    if (engine.context.state !== "running") {
      try {
        await engine.context.resume();
      } catch (_) {
        /* still blocked until the phone allows audio */
      }
      engine.muted = false;
    } else {
      engine.muted = !engine.muted;
    }
    engine.gain.gain.value = engine.muted ? 0 : 1;
    renderAudio();
  });

  function connect() {
    reconnect.hidden = true;
    status.textContent = "Connecting to Windows…";
    audioState.textContent = "Waiting";
    ensureAudio();
    renderAudio();
    startMeter();
    const scheme = location.protocol === "https:" ? "wss:" : "ws:";
    socket = new WebSocket(`${scheme}//${location.host}/api/live/${encodeURIComponent(deviceId)}`);
    socket.binaryType = "arraybuffer";
    socket.onmessage = ({ data }) => {
      if (data instanceof ArrayBuffer) {
        const tag = new Uint8Array(data, 0, Math.min(4, data.byteLength));
        const isAudio = tag[0] === 65 && tag[1] === 85 && tag[2] === 68 && tag[3] === 49;
        if (isAudio) handleAudio(data);
        else handleFrame(data);
        return;
      }
      const event = JSON.parse(data);
      if (event.type === "desktop") {
        handleStatus(event);
      } else if (event.type === "note_saved" || event.type === "note_error") {
        if (event.type === "note_saved") issue.value = "";
        issue.readOnly = false;
        noteStatus.textContent = event.message;
        updateControls();
      } else if (event.type === "approval") {
        pendingApproval = event.id;
        pick("[data-question]").textContent = event.message;
        approval.hidden = false;
        approval.scrollIntoView({ block: "nearest" });
      } else {
        if (event.type === "progress" && event.message.startsWith("Studio audio is unavailable")) {
          audioState.textContent = "No audio";
        }
        result.textContent = event.message;
        result.classList.toggle("error", event.type === "error");
        if (event.type === "result" || event.type === "error") {
          if (event.type === "result") {
            if (input.readOnly) input.value = "";
            if (literal.readOnly) literal.value = "";
          }
          input.readOnly = literal.readOnly = false;
          approval.hidden = true;
          pendingApproval = null;
          running = false;
          updateControls();
          resumeVoice(); // listening mode picks the next phrase up by itself
        }
      }
    };
    socket.onclose = (event) => {
      ready = running = false;
      if (input.readOnly || literal.readOnly) result.textContent = "Disconnected before the result arrived. Check the laptop before retrying.";
      if (issue.readOnly) noteStatus.textContent = "Save unconfirmed. Check the report.";
      input.readOnly = literal.readOnly = issue.readOnly = false;
      approval.hidden = controls.hidden = true;
      pendingApproval = null;
      display.disabled = true;
      reconnect.hidden = false;
      resetInput();
      clearFrame();
      updateControls();
      audioState.textContent = "Audio off";
      stopMeter();
      stopVoice();
      voiceState.textContent = "Reconnect to use voice control";
      status.textContent = event.reason || "Desktop disconnected. Check the agent and reconnect.";
    };
  }

  function close() {
    ready = false;
    clearFrame();
    lifecycle.abort();
    stopVoice();
    resetInput();
    stopMeter();
    if (audio) {
      audio.context.close().catch(() => {});
      audio = null;
    }
    socket.onmessage = socket.onclose = null;
    socket.close();
  }

  function coords(event) {
    const bounds = screen.getBoundingClientRect();
    const fraction = (value) => Math.max(0, Math.min(1, value));
    return {
      x: fraction((event.clientX - bounds.left) / bounds.width),
      y: fraction((event.clientY - bounds.top) / bounds.height),
      display: shownDisplay,
    };
  }

  screen.addEventListener("pointerdown", (event) => {
    if (!ready || running || pointer) return;
    const button = event.pointerType === "touch" ? touch.value :
      ({ 0: "left", 1: "middle", 2: "right" })[event.button];
    if (!button) return;
    event.preventDefault();
    screen.focus({ preventScroll: true });
    screen.setPointerCapture(event.pointerId);
    pointer = { id: event.pointerId, button, y: event.clientY };
    if (button !== "scroll") send({ type: "button", button, down: true, ...coords(event) });
  });
  screen.addEventListener("pointermove", (event) => {
    if (!ready || running || (pointer && pointer.id !== event.pointerId)) return;
    if (event.pointerType === "touch" && !pointer) return;
    if (performance.now() - lastMove < 24 || socket.bufferedAmount > 8192) return;
    lastMove = performance.now();
    if (pointer?.button === "scroll") {
      const vertical = Math.round(Math.max(-1200, Math.min(1200, (event.clientY - pointer.y) * 10)));
      if (vertical) send({ type: "scroll", vertical, ...coords(event) });
      pointer.y = event.clientY;
    } else {
      send({ type: "move", ...coords(event) });
    }
  });
  screen.addEventListener("pointerup", (event) => {
    if (!pointer || pointer.id !== event.pointerId) return;
    if (pointer.button !== "scroll") {
      send({ type: "button", button: pointer.button, down: false, ...coords(event) });
    }
    pointer = null;
  });
  screen.addEventListener("lostpointercapture", () => { if (pointer) resetInput(); });
  screen.addEventListener("pointercancel", resetInput);
  screen.addEventListener("contextmenu", (event) => event.preventDefault());
  screen.addEventListener("wheel", (event) => {
    if (!ready || running) return;
    event.preventDefault();
    const scale = event.deltaMode === 0 ? 2 : 40;
    const delta = (value) => Math.round(Math.max(-1200, Math.min(1200, value * scale)));
    send({ type: "scroll", vertical: delta(-event.deltaY), horizontal: delta(event.deltaX), ...coords(event) });
  }, { passive: false });

  for (const name of ["keydown", "keyup"]) {
    screen.addEventListener(name, (event) => {
      if (!ready || running || !/^[A-Za-z0-9]{1,24}$/.test(event.code)) return;
      event.preventDefault();
      send({ type: "key", code: event.code, down: name === "keydown", repeat: event.repeat });
    });
  }
  screen.addEventListener("blur", resetInput);
  window.addEventListener("blur", resetInput, { signal: lifecycle.signal });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) resetInput();
  }, { signal: lifecycle.signal });
  window.addEventListener("pagehide", close, { signal: lifecycle.signal });

  controls.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (!ready || running || !button) return;
    if (button.dataset.mod) {
      const down = button.getAttribute("aria-pressed") !== "true";
      if (send({ type: "key", code: button.dataset.mod, down })) {
        button.setAttribute("aria-pressed", String(down));
      }
    } else if (button.dataset.key) {
      const code = button.dataset.key;
      send({ type: "key", code, down: true });
      send({ type: "key", code, down: false });
      resetInput();
    }
  });

  shortcut.addEventListener("change", () => {
    if (!ready || running || !shortcut.value) return;
    resetInput();
    const codes = shortcut.value.split(" ");
    for (const code of codes) send({ type: "key", code, down: true });
    for (const code of codes.reverse()) send({ type: "key", code, down: false });
    shortcut.value = "";
  });

  display.addEventListener("change", () => {
    resetInput();
    clearFrame();
    ready = false;
    display.disabled = true;
    updateControls();
    send({ type: "display", display: Number(display.value) });
  });
  function run(text, field) {
    if (!ready || running || !text.trim()) return;
    pauseVoice(); // the mic stays shut while the laptop works
    if (voiceWanted) voiceState.textContent = "Listening resumes after this command…";
    resetInput();
    const type = field === literal ? "text" : "command";
    if (!send({ type, text })) {
      result.textContent = "Connection lost. Reconnect to run your command.";
      return;
    }
    if (field) field.readOnly = true;
    running = true;
    result.classList.remove("error");
    result.textContent = type === "command" ? "Waiting for the laptop…" : "Sending keystrokes…";
    result.scrollIntoView({ block: "nearest" });
    updateControls();
  }

  // ---------- voice ----------
  // One tap starts a listening mode that stays open: every finished phrase runs,
  // and the mic re-arms once the command's result comes back. Tapping again ends it.
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  let listening = null;
  let voiceWanted = false;
  let voiceTimer = null;
  let voiceFailures = 0;

  function paintVoice() {
    voiceButton.classList.toggle("listening", Boolean(listening));
    voiceButton.setAttribute("aria-pressed", listening ? "true" : "false");
    voiceButton.textContent = voiceWanted ? "🎙 Listening…" : "🎙 Speak";
  }

  function stopVoice() {
    voiceWanted = false;
    pauseVoice();
    paintVoice();
  }

  // Drop the live recognition without changing the operator's intent.
  function pauseVoice() {
    clearTimeout(voiceTimer);
    voiceTimer = null;
    const current = listening;
    listening = null;
    if (current) {
      try {
        current.abort();
      } catch (_) {
        /* already stopped */
      }
    }
  }

  // Re-open the mic as soon as the laptop is idle again.
  function resumeVoice() {
    if (!voiceWanted || listening || !ready || running) return;
    clearTimeout(voiceTimer);
    voiceTimer = setTimeout(() => {
      voiceTimer = null;
      listen();
    }, 250);
  }

  function listen() {
    if (!Recognition || listening || !ready || running) return;
    const recognition = new Recognition();
    recognition.lang = "en-US";
    recognition.interimResults = true;
    recognition.continuous = true;
    recognition.maxAlternatives = 1;
    recognition.onresult = (event) => {
      voiceFailures = 0;
      let finalText = "";
      let interimText = "";
      for (let index = event.resultIndex; index < event.results.length; index += 1) {
        const result = event.results[index];
        if (result.isFinal) finalText += result[0].transcript;
        else interimText += result[0].transcript;
      }
      const shown = (finalText || interimText).trim();
      if (shown) input.value = shown;
      const phrase = finalText.trim();
      if (phrase) {
        pauseVoice();
        run(phrase, input);
      }
    };
    recognition.onerror = (event) => {
      const code = event.error;
      if (code === "not-allowed" || code === "service-not-allowed") {
        voiceWanted = false;
        voiceState.textContent = "Microphone permission is blocked for this site.";
      } else if (code === "audio-capture") {
        voiceFailures += 1;
        if (voiceFailures >= 3) {
          voiceWanted = false;
          voiceState.textContent = "No microphone is answering — tap Speak to try again.";
        }
      } else if (code !== "no-speech" && code !== "aborted") {
        voiceFailures += 1;
        if (voiceFailures >= 5) {
          voiceWanted = false;
          voiceState.textContent = "Voice input keeps stopping — tap Speak to try again.";
        }
      }
      if (listening === recognition) listening = null;
      paintVoice();
    };
    recognition.onend = () => {
      if (listening === recognition) listening = null;
      paintVoice();
      if (!voiceWanted) voiceState.textContent = "Tap Speak once, then keep talking";
      resumeVoice();
    };
    listening = recognition;
    paintVoice();
    voiceState.textContent = "Listening — say a command. Tap to stop.";
    try {
      recognition.start();
    } catch (_) {
      listening = null;
      paintVoice();
      voiceState.textContent = "Voice input could not start — try again.";
    }
  }

  voiceButton.addEventListener("click", () => {
    if (voiceWanted) {
      stopVoice();
      voiceState.textContent = "Tap Speak once, then keep talking";
      return;
    }
    if (!Recognition) {
      voiceState.textContent = "Voice input is not available in this browser — type it instead.";
      return;
    }
    voiceWanted = true;
    voiceFailures = 0;
    listen();
  });
  fillButton.addEventListener("click", () => run("fill my details"));
  captchaButton.addEventListener("click", () => run("solve the captcha"));

  function projectName() {
    const name = project.value.trim().toLowerCase();
    if (/^[a-z0-9][a-z0-9_-]{0,63}$/.test(name)) return name;
    project.focus();
    result.textContent = "Enter a registered project name, for example chatscream.";
    return "";
  }

  pick("[data-form]").addEventListener("submit", (event) => {
    event.preventDefault();
    run(input.value, input);
  });
  pick("[data-dictate]").addEventListener("submit", (event) => {
    event.preventDefault();
    run(literal.value, literal);
  });
  pick("[data-ram]").addEventListener("click", () => run("free up RAM"));
  for (const button of view.querySelectorAll("[data-beta]")) {
    button.addEventListener("click", () => {
      const name = projectName();
      if (name) run(button.dataset.beta + " " + name);
    });
  }
  pick("[data-notes]").addEventListener("submit", (event) => {
    event.preventDefault();
    const name = projectName();
    if (!name || !issue.value.trim() || !ready || issue.readOnly) return;
    if (send({ type: "note", project: name, text: issue.value })) {
      issue.readOnly = true;
      noteStatus.textContent = "Saving…";
      updateControls();
    }
  });
  approval.addEventListener("click", (event) => {
    const button = event.target.closest("[data-answer]");
    if (button && pendingApproval) {
      send({ type: "approval", id: pendingApproval, approved: button.dataset.answer === "yes" });
      pendingApproval = null;
      approval.hidden = true;
    }
  });
  stop.addEventListener("click", () => send({ type: "cancel" }));
  reconnect.addEventListener("click", connect);
  pick("[data-back]").addEventListener("click", () => { close(); back(); });
  updateControls();
  connect();
  return close;
};

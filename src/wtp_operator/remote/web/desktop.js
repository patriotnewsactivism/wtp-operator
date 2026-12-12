window.openDesktop = (view, deviceId, back) => {
  "use strict";
  view.innerHTML = `
    <section class="card desktop-panel">
      <div class="desktop-toolbar">
        <button type="button" class="btn" data-back>Computers</button>
        <label>Display <select data-display disabled></select></label>
        <button type="button" class="btn" data-connect hidden>Reconnect</button>
      </div>
      <p role="status" data-status>Connecting to Windows…</p>
      <canvas data-screen tabindex="0" aria-label="Windows desktop. Focus to send keyboard input." hidden></canvas>
      <div class="desktop-toolbar" data-controls hidden>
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
    </section>
    <section class="card desktop-command">
      <form data-form>
        <label>Mode <select data-mode>
          <option value="command">Run a command</option>
          <option value="text">Type into Windows</option>
        </select></label>
        <label for="desktop-text">Type or use your keyboard’s microphone</label>
        <textarea id="desktop-text" maxlength="2000" rows="2" required
                  placeholder="Switch to Notepad then maximize it"></textarea>
        <div class="desktop-toolbar">
          <button type="submit" class="btn primary" data-send disabled>Run command</button>
          <button type="button" class="btn" data-stop disabled>Stop</button>
        </div>
      </form>
      <div class="desktop-approval" data-approval hidden>
        <strong data-question></strong>
        <div class="desktop-toolbar">
          <button type="button" class="btn primary" data-answer="yes">Approve</button>
          <button type="button" class="btn" data-answer="no">Decline</button>
        </div>
      </div>
      <output data-result aria-live="polite"></output>
    </section>`;

  const pick = (selector) => view.querySelector(selector);
  const screen = pick("[data-screen]");
  const context = screen.getContext("2d");
  const display = pick("[data-display]");
  const touch = pick("[data-touch]");
  const controls = pick("[data-controls]");
  const shortcut = pick("[data-shortcut]");
  const reconnect = pick("[data-connect]");
  const mode = pick("[data-mode]");
  const input = pick("textarea");
  const submit = pick("[data-send]");
  const stop = pick("[data-stop]");
  const status = pick("[data-status]");
  const approval = pick("[data-approval]");
  const result = pick("[data-result]");
  const modifiers = [...view.querySelectorAll("[data-mod]")];
  const lifecycle = new AbortController();
  let socket, pointer, pendingApproval, lastMove = 0;
  let ready = false, running = false, decoding = false, generation = 0, shownDisplay = 0;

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
    stop.disabled = !running;
    controls.querySelectorAll("button").forEach((button) => { button.disabled = running; });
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

  function handleFrame(blob) {
    if (decoding || !ready) return;
    decoding = true;
    const frameGeneration = generation;
    const image = new Image();
    const url = URL.createObjectURL(blob);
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

  function connect() {
    reconnect.hidden = true;
    status.textContent = "Connecting to Windows…";
    const scheme = location.protocol === "https:" ? "wss:" : "ws:";
    socket = new WebSocket(`${scheme}//${location.host}/api/live/${encodeURIComponent(deviceId)}`);
    socket.onmessage = ({ data }) => {
      if (data instanceof Blob) {
        handleFrame(data);
        return;
      }
      const event = JSON.parse(data);
      if (event.type === "desktop") {
        handleStatus(event);
      } else if (event.type === "approval") {
        pendingApproval = event.id;
        pick("[data-question]").textContent = event.message;
        approval.hidden = false;
      } else {
        result.textContent = event.message;
        if (event.type === "result" || event.type === "error") {
          approval.hidden = true;
          pendingApproval = null;
          running = false;
          updateControls();
        }
      }
    };
    socket.onclose = (event) => {
      ready = running = false;
      approval.hidden = controls.hidden = true;
      pendingApproval = null;
      display.disabled = true;
      reconnect.hidden = false;
      resetInput();
      clearFrame();
      updateControls();
      status.textContent = event.reason || "Desktop disconnected. Check the agent and reconnect.";
    };
  }

  function close() {
    ready = false;
    clearFrame();
    lifecycle.abort();
    resetInput();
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
  mode.addEventListener("change", () => {
    submit.textContent = mode.value === "text" ? "Type into Windows" : "Run command";
    input.placeholder = mode.value === "text" ? "Text for the focused Windows app" :
      "Switch to Notepad then maximize it";
  });
  pick("[data-form]").addEventListener("submit", (event) => {
    event.preventDefault();
    if (!ready || running || !input.value.trim()) return;
    resetInput();
    if (send({ type: mode.value, text: input.value })) {
      running = mode.value === "command";
      result.textContent = running ? "Preparing command…" : "Sending text…";
      input.value = "";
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
  connect();
  return close;
};

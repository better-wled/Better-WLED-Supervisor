/* Added to WLED's interface: the list of controllers in the toolbar, and the offer to install
   firmware. Runs inside WLED's page, so everything is in this function and named better-*. */
(() => {
  const { root, id } = document.currentScript.dataset;
  const SELECTED = "better-wled/selected";
  const make = (tag, props = {}, ...children) => { const e = Object.assign(document.createElement(tag), props); e.append(...children); return e; };
  const pause = (ms) => new Promise((done) => setTimeout(done, ms));

  document.head.append(make("style", { textContent: `
    /* A button of WLED's toolbar; its own styles do the rest. */
    .better-pick .tab-label { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
    .better-pick .icons { height: 24px; vertical-align: top; }
    .better-pick { position: relative; max-width: 240px; cursor: pointer; }
    .better-pick .tab-label::after { content: ""; display: inline-block; margin-left: 8px; vertical-align: 2px; border: 5px solid transparent; border-top-color: currentColor; border-bottom: 0; }
    #better-place .better-pick { float: left; min-width: 44px; max-width: 240px; margin: 0; border-radius: 0; padding: 14px 14px 10px; border: 0; background: transparent; color: #ccc; font: 17px Verdana, sans-serif; }
    #better-place .better-pick:hover { background: #333; color: #eee; }
    #better-place .icons { display: inline-block; height: 24px; margin: -2px 0 4px; }
    #better-place .tab-label { margin: 0 0 -5px; padding-bottom: 4px; }
    /* Its list looks like WLED's lists of effects and presets. */
    .better-menu { position: fixed; z-index: 10000; box-sizing: border-box; min-width: 240px; max-width: calc(100vw - 16px); overflow: auto; padding: 12px 12px 0; border-radius: 10px; background: linear-gradient(rgba(0,0,0,.15), rgba(0,0,0,.1)), var(--c-3, #333); box-shadow: 4px 4px 10px 4px var(--c-1, #111); }
    .better-menu button { display: block; box-sizing: border-box; width: 100%; min-height: 42px; margin: 0 0 12px; padding: 9px 20px 7px; overflow: hidden; border: 1px solid var(--c-2, #222); border-radius: 21px; background: var(--c-2, #222); color: var(--c-d, #ddd); font: 19px Verdana, sans-serif; text-align: center; white-space: nowrap; text-overflow: ellipsis; cursor: pointer; }
    .better-menu button[aria-checked=true] { background: var(--c-4, #444); border-color: var(--c-4, #444); color: var(--c-f, #fff); }
    .better-menu button:hover { background: var(--c-5, #555); }
    .better-menu button:focus-visible { outline: 2px solid var(--c-l, #48a); }
    .better-menu .better-new { background: linear-gradient(rgba(0,0,0,.25), rgba(0,0,0,.25)), var(--c-l, #48a); border-color: transparent; color: #fff; }
    .better-menu .better-new:hover { background: var(--c-l, #48a); }
    @media (max-width: 1249px) and (min-width: 1024px) { .better-pick { max-width: 130px; } .top .btnwrap button { padding-left: 8px; padding-right: 8px; } }
    @media (max-width: 1023px) and (min-width: 640px) { .top .btnwrap .better-pick { width: auto; max-width: 160px; padding-left: 8px; padding-right: 8px; } }
    @media (max-width: 639px) { .top .btnwrap button { width: 16.6%; } .top .btnwrap .better-pick { display: flex; justify-content: center; gap: 8px; width: 100%; max-width: none; } }
    .better-logo { position: relative; width: max-content; max-width: 100%; margin: 0 auto; }
    .better-banner { position: absolute; right: -24px; top: 1px; width: 60px; transform: rotate(30deg); background: #ffd400; color: #111; font: bold 12px/16px Verdana, sans-serif; text-align: center; box-shadow: 0 1px 3px rgba(0,0,0,.6); pointer-events: none; }
    .better-overlay { position: fixed; inset: 0; z-index: 10001; /* above WLED's own pop-up */ display: flex; align-items: center; justify-content: center; background: rgba(0,0,0,.7); }
    .better-dialog { box-sizing: border-box; max-width: 500px; max-height: calc(100% - 40px); margin: 20px; padding: 25px; overflow: auto; border-radius: 10px; background: var(--c-1, #111); color: var(--c-f, #fff); box-shadow: 0 4px 6px rgba(0,0,0,.3); }
    .better-dialog:has(.better-console) { width: 500px; }
    .better-dialog h2 { margin-top: 0; }
    .better-dialog [hidden] { display: none !important; }
    .better-dialog label { display: block; margin: 12px 0; text-align: left; }
    .better-dialog input:not([type=checkbox]) { box-sizing: border-box; width: 100%; margin: 4px 0 0; padding: 10px; font: inherit; text-align: left; color: inherit; background: var(--c-3, #333); border: 1px solid var(--c-5, #555); border-radius: 10px; }
    .better-dialog [role=alert] { color: #f00; }
    .better-buttons { display: flex; flex-wrap: wrap; justify-content: center; gap: 8px; margin-top: 20px; }
    .better-buttons .btn { margin: 0; }` }));

  /* --- The list of controllers --- */
  const ICON = '<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2"><rect x="6" y="6" width="12" height="12" rx="1"/><path d="M10 10h4v4h-4zM9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/></svg>';
  const label = make("p", { className: "tab-label", textContent: "Controllers" });
  const picker = make("button", { type: "button", className: "better-pick", id: "buttonBetter", ariaHasPopup: "menu", ariaExpanded: "false" }, make("i", { className: "icons", ariaHidden: "true", innerHTML: ICON }), label);
  const menu = make("div", { className: "better-menu", role: "menu", ariaLabel: "Controllers" });
  let devices = [];

  async function list() {
    try { devices = await (await fetch(`${root}/devices`)).json(); } catch { return; }
    const current = devices.find((device) => device.id === id);
    label.textContent = current ? current.name : "Controllers";
    picker.ariaLabel = `Controller: ${label.textContent}`;
    if (menu.isConnected) return; // do not change an open list
    const item = (text, onclick, props = {}) => {
      const entry = make("button", { type: "button", textContent: text, tabIndex: -1, onclick: () => { close(); onclick(); }, ...props });
      entry.setAttribute("role", props.ariaChecked ? "menuitemradio" : "menuitem");
      return entry;
    };
    menu.replaceChildren(
      ...devices.map((device) => item(device.name, () => {
        if (device.id === id) return;
        localStorage.setItem(SELECTED, device.id);
        label.textContent = device.name;
        location.replace(`${root}/d/${encodeURIComponent(device.id)}/`);
      }, { ariaChecked: String(device.id === id) })),
      ...(current && !current.ours && !document.getElementById("better-place") ? [item("Install Better WLED", () => ask(true))] : []),
      item("+ New Device", () => { location.href = `${root}/firmware/#new`; }, { className: "better-new" }),
    );
    window.size?.();
  }

  function open() {
    if (!menu.childElementCount) return;
    const { left, bottom, width } = picker.getBoundingClientRect();
    document.body.append(menu);
    picker.ariaExpanded = "true";
    menu.style.top = `${bottom + 6}px`;
    menu.style.maxHeight = `${innerHeight - bottom - 14}px`;
    menu.style.left = `${Math.max(8, Math.min(width > menu.offsetWidth ? left + (width - menu.offsetWidth) / 2 : left, innerWidth - menu.offsetWidth - 8))}px`;
    (menu.querySelector("[aria-checked=true]") || menu.firstChild).focus();
  }
  function close(refocus = false) {
    if (!menu.isConnected) return;
    menu.remove();
    picker.ariaExpanded = "false";
    if (refocus) picker.focus();
  }
  picker.onclick = () => { if (menu.isConnected) close(); else open(); };
  menu.onkeydown = (event) => {
    const items = [...menu.children], at = items.indexOf(document.activeElement);
    const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: -1 }[event.key];
    if (to !== undefined) { event.preventDefault(); items.at(to % items.length).focus(); }
    if (event.key === "Escape" || event.key === "Tab") { event.preventDefault(); close(true); }
  };
  document.addEventListener("pointerdown", (event) => { if (!menu.contains(event.target) && !picker.contains(event.target)) close(); }, true);
  addEventListener("resize", () => close());

  /* Power, Peek, Timer, Sync, PC Mode, Info, Config, and the controllers. */
  function arrange(toolbar) {
    const config = [...toolbar.children].find((button) => /settings/.test(button.getAttribute("onclick")));
    const order = ["buttonPower", "buttonSr", "buttonNl", "buttonSync", "buttonPcm", "buttonI"].map((name) => document.getElementById(name));
    toolbar.prepend(...[...order, config].filter(Boolean));
    toolbar.append(picker);
  }

  /* --- WLED's Info page, for controllers with Better WLED ---
     Only what is shown: Home Assistant and updates compare the version the controller reports. */
  function brand() {
    const original = window.populateInfo, logo = document.querySelector("#imgw .wi");
    if (!original || !logo) return;
    const banner = make("div", { className: "better-banner", textContent: "Better" });
    const wrap = make("div", { className: "better-logo" });
    logo.replaceWith(wrap);
    wrap.append(logo);
    window.populateInfo = (info) => {
      const ours = String(info.repo).toLowerCase() === "better-wled/better-wled";
      if (ours) wrap.append(banner); else banner.remove();
      const versions = { "WLED version": [info.ver], "Better WLED version": [info.better || "Before 1.7.0"] };
      return original(ours ? { ...info, ver: `${info.ver}-better`, cn: `Better ${info.cn || "WLED"}`, u: { ...versions, ...info.u } } : info);
    };
  }

  /* --- The offer to install --- */
  async function api(path, body) {
    const response = await fetch(`${root}/firmware/${path}`, body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const answer = await response.json().catch(() => ({}));
    if (!response.ok) throw Object.assign(new Error(answer.error || "Better WLED did not answer. Try again."), { pin: answer.pin });
    return answer;
  }

  function dialog(title, ...content) {
    const heading = make("h2", { textContent: title, id: "better-title", tabIndex: -1 });
    const box = make("div", { className: "better-dialog", role: "dialog", ariaModal: "true" }, heading, ...content);
    box.setAttribute("aria-labelledby", "better-title");
    const overlay = make("div", { className: "better-overlay" }, box);
    document.body.append(overlay);
    heading.focus();
    return overlay;
  }
  const button = (text, onclick) => make("button", { className: "btn", type: "button", textContent: text, onclick });
  const text = (content) => make("p", { textContent: content });

  function offer(info) {
    const install = info.kind === "install", both = info.kind === "update" && info.better_update;
    const now = info.better_now ? `Better WLED ${info.better_now}` : "an earlier Better WLED";
    const alert = make("p", { role: "alert" });
    const never = make("input", { type: "checkbox" });
    const ssid = make("input", { value: info.ssid, maxLength: 32, autocomplete: "off" });
    const password = make("input", { type: "password", maxLength: 64, autocomplete: "new-password" });
    const wifi = info.wifi_needed ? [
      text("Enter your WiFi, so that it is built in and the controller reconnects by itself even after a reset."),
      make("label", {}, "Network name", ssid), make("label", {}, "Password", password),
    ] : [];
    const pin = make("input", { type: "password", inputMode: "numeric", maxLength: 4, autocomplete: "off" });
    const pinRow = make("label", { hidden: true }, "PIN of this controller", pin);
    const start = async (keep = false) => {
      alert.textContent = "";
      buttons.forEach((b) => { b.disabled = true; });
      try {
        const body = { keep, pin: pin.value, ...(info.wifi_needed && { wifi: { ssid: ssid.value, password: password.value } }) };
        const { id: job } = await api(`upgrade/${info.mac}`, body);
        overlay.remove();
        shown = false;
        progress(info, job);
      } catch (error) {
        alert.textContent = error.message;
        if (error.pin) { pinRow.hidden = false; pin.value = ""; }
        buttons.forEach((b) => { b.disabled = false; });
        if (error.pin) pin.focus();
      }
    };
    const buttons = [
      info.board
        ? button(install ? "Install" : both ? "Update both" : "Update", () => start(info.kind === "better"))
        : button("Choose the board", () => { location.href = `${root}/firmware/#new=${info.mac}`; }),
      ...(info.board && both ? [button("Update only Better WLED", () => start(true))] : []),
      button("Not now", async () => {
        overlay.remove();
        shown = false;
        await api(`dismiss/${info.mac}`, { never: never.checked }).catch(() => {});
      }),
    ];
    const overlay = dialog(
      install ? "✨ Install Better WLED?" : info.kind === "better" ? "✨ New Better WLED version" : "✨ New WLED version",
      text(info.kind === "better"
        ? `${info.name} runs ${now}. Version ${info.better} can be installed over WiFi. WLED itself stays at ${info.version}.`
        : install
        ? `${info.name} runs the regular WLED ${info.version}. Better WLED can install version ${info.latest} over WiFi.`
        : `${info.name} runs WLED ${info.version}. Better WLED can install version ${info.latest} over WiFi.`),
      ...(both ? [text(`Better WLED ${info.better} is also available; the controller has ${now}. A new WLED version always comes with it, or you can update only Better WLED and stay on WLED ${info.version}.`)] : []),
      text("Your settings and presets are copied to Home Assistant first, and stay as they are."),
      ...(info.board ? wifi : [text("Better WLED could not tell which board this is, so choose it first.")]),
      pinRow,
      make("label", {}, never, " Don't ask again for this controller"),
      ...(info.failed ? [text(`Last time: ${info.failed}`)] : []),
      alert, make("div", { className: "better-buttons" }, ...buttons),
    );
  }

  async function progress(info, key) {
    const step = make("p", { role: "status", textContent: "Starting…" });
    const close = button("Continue in the background", () => { open = false; overlay.remove(); });
    let open = true;
    const { Console } = await import(`${root}/firmware/usb/console.js`).catch(() => ({}));
    const view = Console && new Console();
    const overlay = dialog(info.name, step, ...(view ? [view.element] : []), make("div", { className: "better-buttons" }, close));
    let going = true;
    view?.follow(`${root}/firmware/log/${key}`, () => open && going);
    while (open) {
      try {
        const job = (await api("jobs")).find((j) => j.device === key);
        if (!job) { close.click(); return; }
        const running = job.state === "running" || job.state === "waiting";
        const time = `${Math.floor(job.seconds / 60)}:${String(job.seconds % 60).padStart(2, "0")}`;
        step.textContent = job.state === "running" ? `${job.step}… ${job.files ? `${job.files} files, ` : ""}${time}` : job.step;
        if (!running) {
          going = false;
          close.textContent = "Close";
          if (job.state === "done" && job.action === "update") close.onclick = () => location.reload();
          return;
        }
      } catch { /* the app may be busy; ask again */ }
      await pause(2000);
    }
  }

  let shown = false;
  async function ask(asked = false) {
    if (!asked) await pause(1500); // let WLED load first; it can only answer a few requests at a time
    let info;
    try { info = await api(`offer/${id}${asked ? "?asked" : ""}`); } catch (error) { if (!asked) return; info = { reason: error.message }; }
    if (shown) return;
    if (!info.kind) {
      if (!asked) return;
      const overlay = dialog("Install Better WLED", text(info.reason), make("div", { className: "better-buttons" }, button("Close", () => overlay.remove())));
      return;
    }
    shown = true;
    offer(info);
  }

  document.addEventListener("DOMContentLoaded", () => {
    const toolbar = document.querySelector(".top .btnwrap"), place = document.getElementById("better-place");
    if (!toolbar && !place) return;
    if (place) place.append(picker);
    else {
      arrange(toolbar);
      window.size?.();
      brand();
      ask();
    }
    list();
    document.addEventListener("visibilitychange", () => { if (!document.hidden) list(); });
  });
})();

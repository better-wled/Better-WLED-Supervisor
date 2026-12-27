/* Added to WLED's interface: the list of controllers in the toolbar, and the offer to install
   firmware. Runs inside WLED's page, so everything is in this function and named better-*. */
(() => {
  const { root, id } = document.currentScript.dataset;
  const SELECTED = "better-wled/selected";
  const make = (tag, props = {}, ...children) => { const e = Object.assign(document.createElement(tag), props); e.append(...children); return e; };
  const pause = (ms) => new Promise((done) => setTimeout(done, ms));

  document.head.append(make("style", { textContent: `
    /* A button of WLED's toolbar, whose styles do the rest, with an invisible select over it. */
    .better-pick { position: relative; float: left; max-width: 240px; }
    .better-pick button { width: 100%; }
    .better-pick:hover button { background: var(--c-tbh, #333); color: var(--c-e, #eee); }
    .better-pick:focus-within { outline: 2px solid var(--c-l, #48a); outline-offset: -2px; }
    .better-pick .icons { height: 24px; vertical-align: top; }
    .better-pick .tab-label { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
    .better-pick .tab-label::after { content: " ▾"; line-height: 0; }
    .better-pick select { position: absolute; inset: 0; width: 100%; height: 100%; margin: 0; padding: 0; opacity: 0; cursor: pointer; font-size: 16px; color: #eee; background: #222; }
    .better-pick .better-new { background-color: #1b4f7f; color: #fff; }
    #better-place .better-pick button { min-width: 44px; margin: 0; padding: 14px 14px 10px; border: 0; border-radius: 0; background: transparent; color: #ccc; font: 17px Verdana, sans-serif; }
    #better-place .better-pick:hover button { background: #333; color: #eee; }
    #better-place .icons { display: inline-block; margin: -2px 0 4px; }
    #better-place .tab-label { margin: 0 0 -5px; padding-bottom: 4px; }
    @media (max-width: 1249px) and (min-width: 1024px) { .better-pick { max-width: 130px; } .top .btnwrap button { padding-left: 8px; padding-right: 8px; } }
    @media (max-width: 1023px) { .top .btnwrap .better-pick button { width: 100%; padding-left: 8px; padding-right: 8px; } }
    @media (max-width: 1023px) and (min-width: 640px) { .better-pick { max-width: 160px; } }
    @media (max-width: 639px) { .top .btnwrap button { width: 14.28%; } .top .btnwrap.better-eight > button { width: 12.5%; padding-left: 0; padding-right: 0; } .top .btnwrap.better-eight > button .tab-label { font-size: 12px; line-height: 20px; } .top .btnwrap .better-pick { width: 100%; max-width: none; } .top .btnwrap .better-pick button { display: flex; justify-content: center; gap: 8px; } }
    .better-status .icons { height: 24px; vertical-align: top; }
    .better-status .icons svg { box-sizing: border-box; border-radius: 6px; }
    .better-status .tab-label { white-space: nowrap; }
    @media (max-width: 1023px) { .better-status .tab-label { font-size: 12px; line-height: 20px; } }
    .better-issue { margin: 8px 0; text-align: left; }
    .better-issue b { display: inline-block; margin-right: 8px; padding: 1px 8px; border-radius: 6px; color: #fff; }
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
    .better-buttons .btn { margin: 0; }
    .better-spin::before { content: ""; display: inline-block; width: .7em; height: .7em; margin-right: 8px; border: 2px solid; border-right-color: transparent; border-radius: 50%; animation: better-turn .8s linear infinite; }
    @keyframes better-turn { to { transform: rotate(1turn); } }` }));

  /* --- The list of controllers --- */
  const ICON = '<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2"><rect x="6" y="6" width="12" height="12" rx="1"/><path d="M10 10h4v4h-4zM9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/></svg>';
  const label = make("p", { className: "tab-label", textContent: "Controllers" });
  const select = make("select", { ariaLabel: "Controller" });
  const face = make("button", { type: "button", tabIndex: -1, ariaHidden: "true" }, make("i", { className: "icons", innerHTML: ICON }), label);
  const picker = make("div", { className: "better-pick" }, face, select);

  let started; // how the selected controller did
  async function list() {
    let devices;
    try { devices = await (await fetch(`${root}/devices`)).json(); } catch { return; }
    if (document.activeElement === select && select.options.length) return; // do not change an open list
    started = devices.find((device) => device.id === id)?.started;
    drawRoute(devices.find((device) => device.id === id)?.ring);
    drawStatus();
    const current = !document.getElementById("better-place") && devices.find((device) => device.id === id);
    select.replaceChildren(...devices.map((device) => new Option(device.name, device.id)), ...(current && !current.ours ? [new Option("Install Better WLED", "!")] : []), make("option", { className: "better-new", textContent: "+ New Device", value: "+" }));
    if (!devices.some((device) => device.id === id)) select.prepend(new Option("Choose a controller", ""));
    select.value = devices.some((device) => device.id === id) ? id : "";
    label.textContent = select.selectedOptions[0].text;
    window.size?.();
  }
  select.onchange = () => {
    if (select.value === "!") { select.value = id; ask(true); return; }
    if (select.value === "+") { location.href = `${root}/firmware/#new`; return; }
    if (!select.value) return;
    localStorage.setItem(SELECTED, select.value);
    label.textContent = select.selectedOptions[0].text;
    location.replace(`${root}/d/${encodeURIComponent(select.value)}/`);
  };

  /* Power, Peek, Timer, Sync, Advanced Mode, Info, the console, Config, and the controllers. */
  function arrange(toolbar) {
    const config = [...toolbar.children].find((button) => /settings/.test(button.getAttribute("onclick")));
    const order = ["buttonPower", "buttonSr", "buttonNl", "buttonSync", "buttonPcm", "buttonI"].map((name) => document.getElementById(name));
    order.push(routeButton, statusButton);
    const advanced = document.querySelector("#buttonPcm .tab-label");
    if (advanced) advanced.textContent = "Advanced Mode";
    toolbar.prepend(...[...order, config].filter(Boolean));
    toolbar.append(picker);
  }

  /* --- Over the WiFi or by ESP-NOW, next to Info. Only there while ESP-NOW Ring is on --- */
  const routeIcon = make("i", { className: "icons" }), routeLabel = make("p", { className: "tab-label" });
  const routeButton = make("button", { type: "button", className: "better-status", hidden: true }, routeIcon, routeLabel);
  let route;
  function drawRoute(ring) {
    route = ring;
    routeButton.style.display = ring ? "" : "none";
    routeButton.hidden = !ring;
    document.querySelector(".top .btnwrap")?.classList.toggle("better-eight", Boolean(ring));
    if (!ring) return;
    routeIcon.innerHTML = ICONS[ring.uses ? "ring" : "wifi"];
    routeLabel.textContent = ring.uses ? "ESP" : "WiFi";
    routeButton.title = ring.uses ? `Controlled by ESP-NOW through ${ring.through}. Change to WiFi` : "Controlled over the WiFi. Change to ESP-NOW";
    routeButton.setAttribute("aria-label", routeButton.title);
  }
  routeButton.onclick = async () => {
    const wanted = !route.uses, say = (title, content) => { const overlay = dialog(title, text(content), make("div", { className: "better-buttons" }, button("Close", () => overlay.remove()))); };
    routeButton.disabled = true;
    try {
      await api(`route/${encodeURIComponent(id)}`, { ring: wanted });
      if (!wanted && route.lost) { say("It is not on the WiFi", "It is controlled by ESP-NOW until it is on the WiFi again. Then it changes to WiFi by itself."); return; }
      location.reload(); // the page keeps a connection of the other kind
    } catch (error) { say(wanted ? "ESP-NOW is not possible now" : "Not changed", error.message); }
    finally { routeButton.disabled = false; }
  };

  /* --- The console and what is wrong, next to Info --- */
  const draw = (paths) => `<svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${paths}</svg>`;
  const ICONS = {
    wifi: draw('<path d="M2.500 9.500a14 14 0 0 1 19 0M6 13.300a9 9 0 0 1 12 0M9.300 16.900a4 4 0 0 1 5.400 0M12 20v.1"/>'),
    console: draw('<rect x="2" y="4" width="20" height="16" rx="2"/><path d="M6 9l3 3-3 3M12 15h5"/>'),
    bolt: draw('<path d="M13 3L5 14h6l-1 7 8-11h-6z"/>'),
    crash: draw('<path d="M12 5a5 5 0 0 0-5 5v5a5 5 0 0 0 10 0v-5a5 5 0 0 0-5-5zM12 10v9M8 5L6 3M16 5l2-2M7 12H3M21 12h-4M7 16l-3 2M17 16l3 2"/>'),
    memory: draw('<rect x="3" y="7" width="18" height="9" rx="1"/><path d="M7 16v3M12 16v3M17 16v3M8 10v3M12 10v3M16 10v3"/>'),
    file: draw('<path d="M6 3h8l4 4v14H6zM14 3v4h4M10 12l4 5M14 12l-4 5"/>'),
    restart: draw('<path d="M19 12a7 7 0 1 1-2-5M19 4v4h-4"/>'),
    plug: draw('<path d="M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4"/>'),
    ring: draw('<circle cx="12" cy="5" r="2.5"/><circle cx="5" cy="17" r="2.5"/><circle cx="19" cy="17" r="2.5"/><path d="M10.700 7.200L6.300 14.800M13.300 7.200L17.700 14.800M7.500 17h9"/>'),
    leds: draw('<path d="M9 18h6M10 21h4M8 14a6 6 0 1 1 8 0l-1 2H9z"/>'),
    heat: draw('<path d="M10 14V5a2 2 0 0 1 4 0v9a4 4 0 1 1-4 0zM12 9v8"/>'),
    unknown: draw('<path d="M12 5v9M12 18.5v.5"/>'),
  };
  /* Everything with its own icon, colour and text, the worst first. codes: WLED's errors. line: what the serial port says. */
  const KNOWN = [
    { id: "brownout", icon: "bolt", colour: "#c75300", text: "Brownout", codes: [32, 91], reset: "v", config: "voltage", line: /brownout detector was triggered/i, why: "The voltage dropped too low and the chip restarted. Check the power supply and the cable." },
    { id: "crash", icon: "crash", colour: "#a3129b", text: "Crash", codes: [90], reset: "c", config: "crash", line: /guru meditation|abort\(\) was called|assert failed|stack canary|watchdog got triggered/i, why: "WLED crashed and restarted." },
    { id: "hot", icon: "heat", colour: "#b3261e", text: "Too hot", codes: [30], why: "The temperature is too high." },
    { id: "current", icon: "bolt", colour: "#b3261e", text: "Overload", codes: [31], why: "The LEDs draw too much current." },
    { id: "install", icon: "plug", colour: "#1b5fa8", text: "Install", config: "laptop", why: "It started in Install Mode, so the LEDs are off. Unplug it and plug it into its power supply." },
    { id: "memory", icon: "memory", colour: "#7a5c00", text: "Memory", codes: [3, 7, 8, 33, 34, 35, 37], line: /out of memory|alloc(?:ation)? failed/i, why: "It is short of memory. Use fewer LEDs, segments or usermods." },
    { id: "files", icon: "file", colour: "#7a5c00", text: "Storage", codes: [10, 11, 19], why: "It could not read or save a file. Its storage may be full." },
    { id: "settings", icon: "file", colour: "#7a5c00", text: "Settings", codes: [9], why: "It could not read its settings or a command." },
    { id: "preset", icon: "file", colour: "#7a5c00", text: "Preset", codes: [12], why: "It tried to load a preset that does not exist." },
    { id: "remote", icon: "file", colour: "#7a5c00", text: "Remote", codes: [13, 14], why: "The file with the commands of its remote control is missing." },
    { id: "restart", icon: "restart", colour: "#1b5fa8", text: "Restart", codes: [100], why: "Restart it to use the changed settings." },
    { id: "power", icon: "restart", colour: "#1b5fa8", text: "Power off", codes: [101], why: "Turn its power off and on to use the changed settings." },
  ];
  const NO_LEDS = { id: "leds", icon: "leds", colour: "#1b5fa8", text: "No LEDs", why: "No LEDs are set up. Add them under Config > LED & Hardware." };
  const UNKNOWN = { icon: "unknown", colour: "#d00000", text: "" };
  const SERIAL_ERROR = /^E \(\d+\)|^\[ *\d*\]\[E\]|\b(?:fatal|panic)\b/i;

  const statusLabel = make("p", { className: "tab-label" });
  const statusIcon = make("i", { className: "icons" });
  const statusButton = make("button", { type: "button", className: "better-status", onclick: openConsole }, statusIcon, statusLabel);
  const now = { boot: 0, next: 0, lines: [], codes: new Set(), said: new Map(), reset: "", config: "", up: 0, at: 0, old: false, away: false, ring: "" };
  let view; // while the console is open

  function issues() {
    const found = new Map(), codes = new Set(now.codes), config = now.config || started;
    const add = (issue) => found.set(issue.id, issue);
    if (now.ring) add({ id: "ring", icon: "ring", colour: "#1b5fa8", text: "Ring", why: `No WiFi. Its lights are controlled through ${now.ring} by ESP-NOW. Settings and saving presets need the WiFi.` });
    const noLeds = typeof lastinfo === "object" && lastinfo?.leds?.count === 0;
    if (noLeds && codes.delete(8) && !["laptop", "voltage", "crash"].includes(config)) add(NO_LEDS);
    for (const known of KNOWN) {
      if ((known.reset && known.reset === now.reset) || (known.config && known.config === config) || now.said.has(known.id)) add(known);
      for (const code of known.codes || []) if (codes.delete(code)) add(known);
    }
    for (const code of codes) add({ ...UNKNOWN, id: `error ${code}`, why: `WLED reports error ${code}.` });
    if (now.said.has("?")) add({ ...UNKNOWN, id: "?", why: now.said.get("?") });
    const order = (issue) => { const at = KNOWN.indexOf(issue); return at >= 0 && at < 4 ? at : issue.icon === "unknown" ? 4 : 5 + at; };
    return [...found.values()].sort((a, b) => order(a) - order(b));
  }
  /* What was cleared stays away until the controller starts again. */
  const SEEN = "better-status-seen";
  function cleared() {
    try { const { boot, ids } = JSON.parse(localStorage.getItem(SEEN)); return boot === now.boot ? ids : []; } catch { return []; }
  }

  function drawStatus() {
    const seen = cleared(), all = issues().filter((issue) => !seen.includes(issue.id)), worst = all[0];
    const shown = worst || { icon: "console", text: "Console" };
    if (statusButton.dataset.shown !== `${worst?.id}`) {
      statusButton.dataset.shown = `${worst?.id}`;
      statusIcon.innerHTML = ICONS[shown.icon];
      Object.assign(statusIcon.firstChild.style, worst ? { background: worst.colour, color: "#fff", padding: "3px" } : {});
      statusLabel.textContent = shown.text || "\u00a0";
    }
    statusButton.title = worst ? worst.why : "Console";
    statusButton.setAttribute("aria-label", worst ? `Console. ${worst.text || "Error"}: ${worst.why}` : "Console");
    if (!view) return;
    view.list.replaceChildren(...all.map((issue) => {
      const name = make("b", { textContent: issue.text || "!" });
      name.style.background = issue.colour;
      return make("p", { className: "better-issue" }, name, issue.why);
    }));
    const info = typeof lastinfo === "object" && lastinfo || {}, minutes = Math.floor((now.up + Date.now() - now.at) / 60000);
    view.about.textContent = now.ring ? "" : now.away ? "It is not responding." : [
      now.up && `On for ${minutes >= 1440 ? `${Math.floor(minutes / 1440)} days` : minutes >= 60 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : `${minutes} min`}.`,
      info.wifi && `WiFi signal ${info.wifi.signal}%.`,
      info.leds?.pwr > 0 && `LEDs about ${info.leds.pwr} mA. WLED calculates that from their colours; it is not measured.`,
    ].filter(Boolean).join(" ");
  }

  const clock = (at) => new Date(at).toLocaleTimeString([], { hour12: false });
  function say(line) {
    now.lines.push(line);
    now.lines.splice(0, now.lines.length - 1000);
    view?.console?.write(line);
  }
  /* One line of the controller: "<ms since its start> <text>". */
  function hear(raw) {
    const [, ms, line] = /^(\d+) (.*)$/.exec(raw) || [];
    if (line === undefined) return;
    const known = KNOWN.find((issue) => issue.line?.test(line)), code = /^WLED error (\d+)$/.exec(line)?.[1];
    if (known) now.said.set(known.id, line); else if (SERIAL_ERROR.test(line)) now.said.set("?", line);
    const why = code && KNOWN.find((issue) => issue.codes?.includes(Number(code)))?.why;
    say(`${clock(now.at - now.up + Number(ms))} ${line}${why && code !== "8" ? `: ${why}` : ""}`);
  }

  async function listen() {
    try {
      const response = await fetch(`${root}/d/${encodeURIComponent(id)}/better/log?after=${now.next}`, { cache: "no-store" });
      now.ring = decodeURIComponent(response.headers.get("X-Better-Ring") || "");
      if (now.ring) { now.away = false; return; }
      if (response.status === 502) throw new Error();
      const text = response.ok ? await response.text() : "", end = text.indexOf("\n");
      let about;
      try { about = JSON.parse(text.slice(0, end)); } catch { /* not an answer of this */ }
      if (!about?.boot) { now.old = true; now.away = false; return; }
      if (now.boot && now.boot !== about.boot) {
        say("--- It started again ---");
        Object.assign(now, { boot: about.boot, next: 0, said: new Map(), codes: new Set() });
        return listen();
      }
      Object.assign(now, { boot: about.boot, next: about.next, up: about.up, at: Date.now(), reset: about.reset, config: about.config, away: false });
      about.errors.forEach((code) => now.codes.add(code));
      text.slice(end + 1).split("\n").forEach(hear);
    } catch {
      if (!now.away && view) say(`${clock(Date.now())} Not responding…`);
      now.away = true;
    } finally { drawStatus(); }
  }
  let listening = 0; // the last loop; opening the console starts a faster one
  async function keepListening() {
    const mine = ++listening;
    while (mine === listening && !now.old) {
      if (!document.hidden) await listen();
      if (mine !== listening) return;
      await pause(view ? 1000 : 15000);
    }
  }

  async function openConsole() {
    if (view) return;
    const list = make("div"), about = make("p"), place = make("div"), copied = () => { copy.textContent = "Copied"; setTimeout(() => { copy.textContent = "Copy"; }, 1500); };
    const copy = button("Copy", async () => {
      const all = now.lines.join("\n");
      try { await navigator.clipboard.writeText(all); } catch { // plain http
        const area = make("textarea", { value: all }); box.append(area); area.select(); document.execCommand("copy"); area.remove();
      }
      copied();
    });
    const clear = button("Clear", () => {
      localStorage.setItem(SEEN, JSON.stringify({ boot: now.boot, ids: [...cleared(), ...issues().map((issue) => issue.id)] }));
      now.lines.length = 0;
      view.console?.clear();
      drawStatus();
    });
    const close = () => { overlay.remove(); view = null; document.removeEventListener("keydown", escape); statusButton.focus(); };
    const escape = (event) => { if (event.key === "Escape") close(); };
    const overlay = dialog("Console", list, about, place, make("div", { className: "better-buttons" }, copy, clear, button("Close", close)));
    const box = overlay.firstChild;
    document.addEventListener("keydown", escape);
    view = { list, about };
    drawStatus();
    const { Console } = await import(`${root}/firmware/usb/console.js`).catch(() => ({}));
    if (!view || !Console) return;
    view.console = new Console();
    place.append(view.console.element);
    view.console.write(...now.lines);
    if (now.old) view.console.write("This controller cannot send its serial output yet. It needs Better WLED 1.22.0 or later.");
    else keepListening();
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

  /* Without any LED output, WLED says that its memory is full (error 8). Say what it is instead. */
  function explain() {
    const original = window.showToast;
    const why = {
      laptop: "The LEDs are off: this controller started in Install Mode. Unplug it and plug it into its power supply.",
      voltage: "The LEDs are off: the voltage dropped too low when it started. The Firmware page says what to do.",
      crash: "The LEDs are off: it crashed with its GPIO settings. The Firmware page says what to do.",
    };
    if (original) window.showToast = (text, ...more) => {
      const code = /^(?:Error|Note) (\d+):/.exec(text)?.[1];
      if (code) { now.codes.add(Number(code)); drawStatus(); }
      const none = /^Error 8:/.test(text) && typeof lastinfo === "object" && lastinfo.leds?.count === 0;
      return none ? original(why[started] || "No LEDs are set up. Add them under Config > LED & Hardware.") : original(text, ...more);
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
    const start = async (pressed, keep = false) => {
      alert.textContent = "";
      pressed.classList.add("better-spin");
      buttons.forEach((b) => { b.disabled = true; });
      try {
        const body = { keep, all: !install, pin: pin.value, ...(info.wifi_needed && { wifi: { ssid: ssid.value, password: password.value } }) };
        const { id: job, message } = await api(`upgrade/${info.mac}`, body);
        overlay.remove();
        shown = false;
        progress(info, job, message);
      } catch (error) {
        pressed.classList.remove("better-spin");
        alert.textContent = error.message;
        if (error.pin) { pinRow.hidden = false; pin.value = ""; }
        buttons.forEach((b) => { b.disabled = false; });
        if (error.pin) pin.focus();
      }
    };
    const buttons = [
      info.board
        ? button(install ? "Install" : "Update All", (event) => start(event.currentTarget, info.kind === "better"))
        : button("Choose the board", () => { location.href = `${root}/firmware/#new=${info.mac}`; }),
      ...(info.board && both ? [button("Update only Better WLED", (event) => start(event.currentTarget, true))] : []),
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
      ...(both ? [text(`Better WLED ${info.better} is also available; the controller has ${now}. A new WLED version always comes with it, or you can update only Better WLED, and each controller stays on its WLED version.`)] : []),
      ...(install ? [] : [text("This updates all your controllers that need it, one after another.")]),
      text("Your settings and presets are copied to Home Assistant first, and stay as they are."),
      ...(info.board ? wifi : [text("Better WLED could not tell which board this is, so choose it first.")]),
      pinRow,
      make("label", {}, never, install ? " Don't ask again for this controller" : " Don't ask again for this version"),
      ...(info.failed ? [text(`Last time: ${info.failed}`)] : []),
      alert, make("div", { className: "better-buttons" }, ...buttons),
    );
  }

  /* The first time a controller with Better WLED is opened. */
  function greet(info) {
    const done = (then) => async () => {
      overlay.remove();
      shown = false;
      await api(`greeted/${info.device}`, {}).catch(() => {});
      then?.();
    };
    const settings = (page) => done(() => { location.href = `${root}/d/${encodeURIComponent(id)}/settings/${page}`; });
    const overlay = dialog("Better WLED is installed",
      text(!info.leds ? `${info.name} is connected. No LEDs are set up yet, so it does not use any pins. Choose the pin, type and number of your LEDs next.`
        : info.template ? `${info.name} is connected, and the pins of the ${info.template} are filled in. Check the type and number of your LEDs next.`
        : `${info.name} is connected, and its LEDs are set up.`),
      ...(info.usermods.length ? [text(`Installed usermods: ${info.usermods.join(", ")}. Set them up under Config > Usermods.`)] : []),
      text("Your settings and presets are kept in Home Assistant, so they come back after a reset or a new board."),
      make("div", { className: "better-buttons" },
        button(info.leds ? "Check LED settings" : "Set up LEDs", settings("leds")),
        ...(info.usermods.length ? [button("Set up usermods", settings("um"))] : []),
        button(info.leds ? "Done" : "Not now", done())));
  }

  async function progress(info, key, message) {
    const step = make("p", { role: "status", className: "better-spin", textContent: "Starting…" });
    const close = button("Continue in the background", () => { open = false; overlay.remove(); });
    let open = true;
    const { Console } = await import(`${root}/firmware/usb/console.js`).catch(() => ({}));
    const view = Console && new Console();
    const overlay = dialog(info.name, step, ...(message ? [text(message)] : []), ...(view ? [view.element] : []), make("div", { className: "better-buttons" }, close));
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
          step.classList.remove("better-spin");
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
    if (info.kind === "welcome") greet(info); else offer(info);
  }

  document.addEventListener("DOMContentLoaded", () => {
    const toolbar = document.querySelector(".top .btnwrap"), place = document.getElementById("better-place");
    if (!toolbar && !place) return;
    if (place) place.append(picker);
    else {
      arrange(toolbar);
      window.size?.();
      brand();
      explain();
      ask();
      drawStatus();
      setTimeout(keepListening, 3000); // after WLED's own requests
    }
    list();
    document.addEventListener("visibilitychange", () => { if (document.hidden) return; list(); if (!place && !shown) ask(); });
  });
})();

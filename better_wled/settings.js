/* Added to WLED's settings pages, only for controllers with Better WLED: what Home Assistant manages is
   hidden or shown read-only, and some settings are the same for all of them.
   Nothing is taken out of a form, because WLED reads a missing field as off or 0. */
(() => {
  const { root, id, page } = document.currentScript.dataset;
  const all = page === "time" && location.search === "?all";
  const make = (tag, props = {}, ...children) => { const e = Object.assign(document.createElement(tag), props); e.append(...children); return e; };
  const note = (...content) => make("div", { className: "sec" }, make("i", {}, ...content));
  const link = (text, href) => make("a", { href, textContent: text });
  const field = (name) => document.Sf?.elements[name];
  const section = (heading) => [...document.querySelectorAll(".sec > h3")].find((h) => h.textContent.startsWith(heading))?.parentElement;
  const hide = (element) => { if (element) element.style.display = "none"; };

  /* A setting is loose text, its field and a line break. */
  function hideField(name) {
    const input = field(name);
    if (!input) return;
    const line = make("span"), nodes = [input];
    for (let n = input.previousSibling; n && n.nodeName !== "BR" && n.nodeName !== "H3"; n = n.previousSibling) nodes.unshift(n);
    for (let n = input.nextSibling; n; n = n.nextSibling) { nodes.push(n); if (n.nodeName === "BR") break; }
    nodes[0].before(line);
    line.append(...nodes);
    hide(line);
  }

  /* The button that was just pressed turns while the app is busy with it. */
  let pressed;
  document.addEventListener("click", (event) => { pressed = event.target.closest("button"); setTimeout(() => { pressed = undefined; }); }, true);

  async function send(path, body, type = "application/json") {
    const button = pressed;
    button?.classList.add("better-spin");
    const response = await fetch(`${root}/${path}`, { method: "POST", headers: { "Content-Type": type }, body: type === "application/json" ? JSON.stringify(body) : body }).finally(() => button?.classList.remove("better-spin"));
    const answer = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(answer.error || "Better WLED did not answer. Try again.");
    return answer;
  }

  function say(text, error = false) {
    if (!document.getElementById("toast")) document.body.append(make("div", { id: "toast" }));
    window.showToast(text, error);
  }

  /* Its name in the dropdown. */
  function nameButton() {
    const name = make("input", { type: "text", maxLength: 32, autocomplete: "off", ariaLabel: "Name" });
    const alert = make("p", { role: "alert" });
    const cancel = make("button", { type: "button", textContent: "Cancel", onclick: () => close() });
    const form = make("form", { className: "better-name", hidden: true }, name,
      make("p", {}, make("i", { textContent: "Only for this app. Leave it empty to use its original name again." })), alert,
      make("button", { type: "submit", textContent: "Save" }), cancel);
    const open = make("button", { type: "button", textContent: "Edit Controller Name", onclick: async () => {
      alert.textContent = "";
      const devices = await fetch(`${root}/devices`).then((r) => r.json()).catch(() => []);
      name.value = devices.find((device) => device.id === id)?.name ?? "";
      open.style.display = "none";
      form.hidden = false;
      name.select();
    } });
    const close = () => { form.hidden = true; open.style.display = ""; open.focus(); };
    form.onsubmit = async (event) => {
      event.preventDefault();
      alert.textContent = "";
      try { await send(`firmware/rename/${encodeURIComponent(id)}`, { name: name.value }); } catch (error) { alert.textContent = error.message; return; }
      close();
      open.textContent = "Name saved";
      setTimeout(() => { open.textContent = "Edit Controller Name"; }, 2500);
    };
    return make("div", {}, open, form);
  }

  const pages = {
    settings() {
      const buttons = [...document.querySelectorAll("body > button")];
      const find = (path) => buttons.find((b) => new RegExp(`/settings/${path}\\b`).test(b.getAttribute("onclick")));
      hide(find("sec"));
      const time = find("time"), back = buttons[0];
      if (time) time.textContent = "Clock & Macros";
      const go = (text, href) => make("button", { type: "submit", textContent: text, onclick: () => { location.href = href; } });
      back.after(make("h3", { textContent: "Better WLED", className: "better-heading" }), make("i", { textContent: "The same for all your controllers" }),
        ...[find("ui")].filter(Boolean),
        go("Date and Time", `${root}/d/${id}/settings/time?all`), go("Devices & Firmware", `${root}/firmware/`),
        make("h3", { textContent: "This controller", className: "better-heading" }), nameButton());
    },

    /* A controller with the regular WLED. */
    regular() { document.querySelector("body > button")?.after(nameButton()); },

    wifi() {
      const edit = make("p", {}, link("Change them in Better WLED", `${root}/firmware/#edit=${id}`));
      document.querySelector("h2").after(note("These settings are part of the firmware, so you can only view them here.", edit));
      for (const part of document.querySelectorAll(".sec")) if (!part.contains(edit) && part !== section("ESP-NOW")) part.inert = true;
      for (const save of document.querySelectorAll("button[type=submit]")) hide(save);
      for (const name of ["scan", "wifi_add", "wifi_rem"]) hide(document.getElementById(name));
      // The empty lines and separators around those buttons.
      const [scan, remove] = ["scan", "wifi_rem"].map((name) => document.getElementById(name));
      for (const e of [scan?.nextElementSibling, remove?.nextElementSibling, document.querySelector("#net0 > hr"), document.getElementById("wifi_entries")?.nextElementSibling]) if (/^[BH]R$/.test(e?.nodeName)) hide(e);
      hide(document.querySelector("#tx .warn"));
      document.Sf.onsubmit = (event) => event.preventDefault(); // the Enter key
      espnow();
    },

    sync() {
      for (const heading of ["Alexa", "MQTT", "Philips Hue", "Instance List"]) hide(section(heading));
      if (!built()) hide(section("ESP-NOW"));
      for (const name of ["SA", "SH"]) hideField(name);
      // The warning about MQTT and Hue, and the loose lines below it.
      const warning = [...document.querySelectorAll("form > .warn")].find((w) => w.textContent.includes("Hue"));
      for (let n = warning?.nextSibling; n && !n.classList?.contains("sec");) { const next = n.nextSibling; n.remove(); n = next; }
      hide(warning);
    },

    time() {
      const [first] = document.querySelectorAll(".sec");
      if (!all) {
        document.querySelector("h2").textContent = "Clock & Macros";
        first.before(note("Time zone and location are the same for all controllers. ", link("Change them", `${root}/d/${id}/settings/time?all`)));
        hide(first);
        hideField("A0"); // both Alexa fields are on this line
        const timers = section("Timer & Alexa");
        if (timers) timers.querySelector("h3").textContent = "Timer Presets";
        return;
      }
      document.querySelector("h2").textContent = "Date and Time";
      first.before(note("For all controllers with Better WLED. One that is off gets it later."));
      for (let n = first.nextElementSibling; n && n.nodeName !== "BUTTON"; n = n.nextElementSibling) hide(n);
      const form = document.Sf;
      form.noValidate = true; // the hidden fields are not saved here
      form.onsubmit = async (event) => {
        event.preventDefault();
        const signed = (value, side, negative) => (Number(form[value].value) || 0) * (form[side].value === negative ? -1 : 1);
        try {
          await send("firmware/time", {
            en: form.NT.checked, host: form.NS.value, tz: Number(form.TZ.value), offset: Number(form.UO.value) || 0,
            ampm: !form.CF.checked, lt: signed("LT", "LTR", "S"), ln: signed("LN", "LNR", "W"),
          });
          say("Time saved for all controllers.");
        } catch (error) { say(error.message, true); }
      };
    },

    ui() {
      hideField("DS");
      const simple = field("SU"), always = make("input", { type: "checkbox", checked: Boolean(window.betterAdvanced) });
      // WLED has either the one or the other.
      if (simple) {
        simple.addEventListener("change", () => { if (simple.checked) always.checked = false; });
        always.addEventListener("change", () => { if (always.checked) simple.checked = false; });
        (simple.nextElementSibling?.nodeName === "BR" ? simple.nextElementSibling : simple).after(make("label", {}, "Always Advanced Mode: ", always), make("br"));
      }
      const parts = document.querySelectorAll("form > .sec");
      const about = parts[1]?.querySelector("i");
      if (about) about.textContent = "These settings are kept in Home Assistant. They apply to all controllers with Better WLED, in every browser.";
      window.Save = async () => {
        window.SetLS();
        hide(document.getElementById("lssuc"));
        try {
          await send("firmware/ui", { look: localStorage.getItem("wledUiCfg"), simple: simple?.checked === true, advanced: always.checked });
          say("Saved for all controllers.");
        } catch (error) { say(error.message, true); }
      };
      window.uploadFile = async (input, name) => {
        const [file] = input.files;
        if (!file) return;
        try { await send(`firmware/look${name}`, file, "application/octet-stream"); say("File uploaded for all controllers."); } catch (error) { say(error.message, true); }
        input.value = "";
      };
    },
  };

  const built = () => { const missing = document.getElementById("NoESPNOW"); return !missing || missing.classList.contains("hide"); };

  /* Only in firmware built with ESP-NOW. The page cannot be saved, so it gets its own buttons. */
  function espnow() {
    const part = section("ESP-NOW");
    if (!built()) return hide(part);
    if (!part) return;
    const controls = part.querySelector("#ESPNOW"), on = field("RE")?.checked;
    controls.inert = true;
    const change = async (next) => {
      try {
        await send("firmware/espnow/" + id, next);
        say("Saved. The controller restarts.");
        setTimeout(() => location.reload(), 9000);
      } catch (error) { say(error.message, true); }
    };
    const act = (text, next) => make("button", { type: "button", textContent: text, onclick: (event) => { event.target.disabled = true; change(next); } });
    const seen = document.getElementById("ld")?.textContent ?? "";
    if (!on) part.append(act("Turn on", { on: true }));
    else if (/^[0-9a-f]{12}$/i.test(seen)) part.append(act(`Link ${seen}`, { on: true, link: seen }));
  }

  /* When the page has its values: they come as a script. Until then, do not show what is about to be hidden. */
  const wait = make("style", { textContent: "body { visibility: hidden; } .better-heading { margin: 24px 0 4px; } " + (page === "settings" || page === "regular" ? "body { height: auto !important; padding: 24px 0 40px; } " : "body { padding-bottom: 24px; } ") + "[inert] input, [inert] select { color: #999; background: #2a2a2a; } " + '.better-spin::before { content: ""; display: inline-block; width: .7em; height: .7em; margin-right: 8px; border: 2px solid; border-right-color: transparent; border-radius: 50%; animation: better-turn .8s linear infinite; } @keyframes better-turn { to { transform: rotate(1turn); } }' });
  document.head.append(wait);
  const start = () => { if (start.done) return; start.done = true; try { pages[page]?.(); } finally { wait.textContent = wait.textContent.replace(/^body.*?}/, ""); } };
  if (page === "settings" || page === "regular") document.addEventListener("DOMContentLoaded", start);
  else {
    document.addEventListener("load", (event) => { if (/s\.js\?p=/.test(event.target.src)) setTimeout(start); }, true); // after WLED's own work
    setTimeout(() => { wait.textContent = wait.textContent.replace(/^body.*?}/, ""); }, 8000);
  }
})();

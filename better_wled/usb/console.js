/* A small console that shows what is happening, in WLED's page and on the Firmware page. */
const STYLE = `
  .better-console { box-sizing: border-box; width: 100%; height: 180px; margin: 12px 0 0; padding: 8px 10px; overflow: auto; border: 1px solid #333; border-radius: 10px; background: #000; color: #ccc; font: 12px/1.5 ui-monospace, Consolas, Menlo, monospace; text-align: left; white-space: pre-wrap; overflow-wrap: anywhere; cursor: text; -webkit-user-select: text; user-select: text; }
  .better-console:focus-visible { outline: 2px solid #48a; }`;
const KEEP = 1000; // lines

export class Console {
  constructor() {
    if (!document.getElementById("better-console-style")) document.head.append(Object.assign(document.createElement("style"), { id: "better-console-style", textContent: STYLE }));
    this.element = Object.assign(document.createElement("div"), { className: "better-console", tabIndex: 0, ariaLabel: "Console" });
    this.element.setAttribute("role", "log");
    this.element.setAttribute("aria-live", "off"); // the step above it is announced
    this.atEnd = true;
    this.element.onscroll = () => {
      const { scrollTop, scrollHeight, clientHeight, isConnected } = this.element;
      if (isConnected) { this.top = scrollTop; this.atEnd = scrollHeight - scrollTop - clientHeight < 24; }
    };
    this.clear();
  }

  clear() { this.element.replaceChildren(); this.started = Date.now(); this.last = ""; this.job = ""; this.count = 0; }

  write(...lines) {
    this.last = "";
    this.element.append(...lines.map((line) => Object.assign(document.createElement("div"), { textContent: line || " " })));
    while (this.element.childElementCount > KEEP) this.element.firstChild.remove();
    this.settle();
  }

  /* A step with its time. One that only counts further replaces the line before it. */
  step(text) {
    const same = text.replace(/0x[\da-f]+|\d+/g, ""), seconds = Math.floor((Date.now() - this.started) / 1000);
    if (same === this.last) this.element.lastChild.remove();
    this.write(`${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")} ${text}`);
    this.last = same;
  }

  /* Stay at the end, unless someone scrolled up. Also after it was moved in the page. */
  settle() { this.element.scrollTop = this.atEnd ? this.element.scrollHeight : this.top; }

  /* Show what the app notes about a job, for as long as going() says so. */
  async follow(url, going) {
    for (;;) {
      const again = going();
      try {
        const response = await fetch(`${url}?job=${this.job}&after=${this.count}`);
        if (response.ok) {
          const { job, count, lines } = await response.json();
          if (this.job && this.job !== job) this.clear();
          Object.assign(this, { job, count });
          if (lines.length) this.write(...lines);
        }
      } catch { /* ask again */ }
      if (!again) return;
      await new Promise((done) => setTimeout(done, 1000));
    }
  }
}

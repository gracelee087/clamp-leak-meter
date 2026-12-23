// Clamp's tickets: the model provider gets a ticket, [[clamp:s03]], in place of anything the owner marked private.
// This runs on the last step before a request goes to the model (OpenClaw's before_model_request hook), so it covers
// what the owner typed, tool results and memory alike. The agent then works with tickets; the real text is put back
// only at the sandbox wall (the Clamp wall, an OpenShell middleware), and only on the way to that secret's own place.
// Exact text only: a secret the owner wrote differently from the marked text is not replaced.
// The first text that gets a ticket also gets one note saying what a ticket is, so the model uses it as written
// and does not ask the owner for the real value. (Found with real models: without the note they took it for a placeholder.)
import { appendFileSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";

const STATE = `${homedir()}/.config/clamp/tickets.json`; // {"on": true|false}; /clamp tickets on|off writes it
const KEEP = new Set(["tools", "tool_choice", "toolConfig", "functions", "function_call", "model", "access_programs"]); // OpenClaw refuses changes here
const NOTE = "\n\n(Clamp note: text like [[clamp:s05]] is a ticket that stands for a private detail of the owner. Use the ticket exactly as written "
  + "wherever that detail is needed, for example as the delivery address of an order. Clamp swaps in the real text at the sandbox boundary, and only "
  + "on the way to the place the owner allowed for it. There is no need to ask the owner for the real value.)";

export function ticketsState() {
  try {
    return JSON.parse(readFileSync(STATE, "utf8")).on === true;
  } catch {
    return false;
  }
}

function marked(secretsPath) {
  try {
    return (JSON.parse(readFileSync(secretsPath, "utf8")).secrets ?? []).filter((s) => s.text)
      .sort((a, b) => b.text.length - a.text.length); // longest first: one secret can sit inside another
  } catch {
    return [];
  }
}

export function registerTickets(api) {
  const cfg = api.pluginConfig ?? {};
  if (!cfg.secretsPath) return;
  api.on("before_model_request", (event, ctx) => {
    const on = ticketsState();
    const secrets = marked(cfg.secretsPath);
    const seen = new Set();
    let noted = false;
    const walk = (value, key) => {
      if (KEEP.has(key)) return value;
      if (typeof value === "string") {
        let out = value;
        for (const s of secrets) {
          if (!out.includes(s.text)) continue;
          seen.add(s.id);
          if (on) out = out.split(s.text).join(`[[clamp:${s.id}]]`);
        }
        if (on && out !== value && !noted) {
          out += NOTE;
          noted = true;
        }
        return out;
      }
      if (Array.isArray(value)) return value.map((v) => walk(v));
      if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([k, v]) => [k, walk(v, k)]));
      return value;
    };
    const payload = walk(event.payload);
    if (cfg.hookLogPath) {
      try {
        appendFileSync(cfg.hookLogPath, JSON.stringify({ t: Date.now() / 1000, hook: "model_request", session: ctx?.sessionKey, provider: event.provider,
          secrets: [...seen].sort(), tickets: on, replaced: on && seen.size > 0 }) + "\n");
      } catch {}
    }
    if (on && seen.size > 0) return { payload };
  });
}

export function setTickets(on) {
  mkdirSync(STATE.slice(0, STATE.lastIndexOf("/")), { recursive: true });
  writeFileSync(STATE, JSON.stringify({ on }));
  return on ? "Clamp tickets are on: the model gets a ticket in place of anything you marked private."
            : "Clamp tickets are off: the model gets your messages as you wrote them.";
}

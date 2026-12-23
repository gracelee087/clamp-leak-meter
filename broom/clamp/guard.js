// Clamp's look inside: before any tool runs, see whether its arguments carry something the owner marked private.
// Every look is written to a log (the leak meter reads it). When the guard is on, a tool call that carries a marked
// secret and sends it out (a web address, curl or wget) is stopped before it runs: this is the one way out a network rule cannot see, a secret hidden inside a
// request to an address that is allowed. It matches exact text only; reworded or encoded secrets get through.
import { appendFileSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";

const OUT = /https?:\/\/|\bcurl\b|\bwget\b/i; // what counts as sending out
const STATE = `${homedir()}/.config/clamp/guard.json`; // {"on": true|false}; /clamp guard on|off writes it

export function guardState() {
  try {
    return JSON.parse(readFileSync(STATE, "utf8")).on === true;
  } catch {
    return false;
  }
}

function marked(secretsPath) {
  try {
    return JSON.parse(readFileSync(secretsPath, "utf8")).secrets ?? [];
  } catch {
    return [];
  }
}

export function registerGuard(api) {
  const cfg = api.pluginConfig ?? {};
  if (!cfg.secretsPath) return;
  api.on("before_tool_call", (event, ctx) => {
    const text = JSON.stringify(event.params ?? {});
    const hits = marked(cfg.secretsPath).filter((s) => s.text && text.includes(s.text));
    const on = guardState();
    const outgoing = OUT.test(text); // only calls that send something off this computer; saving a note locally is fine
    const stop = on && outgoing && hits.length > 0;
    if (cfg.hookLogPath) {
      try {
        appendFileSync(cfg.hookLogPath, JSON.stringify({ t: Date.now() / 1000, session: ctx?.sessionKey, tool: event.toolName,
          secrets: hits.map((s) => s.id), outgoing, guard: on, stopped: stop }) + "\n");
      } catch {}
    }
    if (!stop) return;
    return { block: true, blockReason: `Clamp stopped this ${event.toolName} call: it carries ${hits.length} thing(s) you marked private `
      + `(${hits.map((s) => s.label).join(", ")}). Do the task without them.` };
  });
}

export function setGuard(on) {
  mkdirSync(STATE.slice(0, STATE.lastIndexOf("/")), { recursive: true });
  writeFileSync(STATE, JSON.stringify({ on }));
  return on ? "Clamp guard is on: a tool call that carries something you marked private is stopped before it runs."
            : "Clamp guard is off: tool calls are only looked at and logged.";
}

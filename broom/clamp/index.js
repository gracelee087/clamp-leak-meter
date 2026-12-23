import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";
import { boxFor, reallyStop, report } from "./stop.js";
import { leaks, paths, receipts, status, turnOff, turnOn } from "./gate.js";
import { registerGuard, setGuard } from "./guard.js";
import { registerTickets, setTickets } from "./tickets.js";

const HELP = [
  "/clamp on        check every OpenShell proposal against your boundary, and tell me here when it says no",
  "/clamp stop      really stop this chat's sandbox: close its network, end what still runs, look again",
  "/clamp receipts  check the receipt chain and show the last decisions",
  "/clamp status    is the gatekeeper on, and is the chain intact",
  "/clamp leaks     the leak receipt: which of your secrets left, and which way",
  "/clamp guard on  stop any tool call that carries something you marked private (off: only log)",
  "/clamp tickets on  give the model a ticket in place of anything you marked private (off: as written)",
  "/clamp off       stop checking",
].join("\n");

export default definePluginEntry({
  id: "clamp",
  name: "Clamp",
  description: "Stop means stop, no means no: a checked stop button and a prover gatekeeper for OpenShell",
  register(api) {
    registerGuard(api);
    registerTickets(api);
    api.registerCommand({
      name: "clamp",
      description: "Clamp: on | stop | receipts | leaks | guard | tickets | status | off",
      acceptsArgs: true,
      requireAuth: true,
      activeRunSafe: true, // works while the agent is still busy
      handler: async (ctx) => {
        const word = (ctx.args ?? "").trim().split(/\s+/)[0] || "stop";
        const p = paths(ctx.config?.plugins?.entries?.clamp?.config);
        try {
          if (word === "stop")
            return { text: ctx.sessionKey ? report(await reallyStop(boxFor(ctx.sessionKey, ctx.config.agents?.defaults?.workspace)))
                                          : "NOT CONFIRMED. I could not tell which chat this is." };
          if (word === "on") return { text: ctx.sessionKey ? await turnOn(ctx.sessionKey, p) : "I could not tell which chat this is." };
          if (word === "off") return { text: await turnOff() };
          if (word === "status") return { text: await status(p) };
          if (word === "receipts") return { text: await receipts(p) };
          if (word === "guard") return { text: setGuard((ctx.args ?? "").trim().split(/\s+/)[1] !== "off") };
          if (word === "tickets") return { text: setTickets((ctx.args ?? "").trim().split(/\s+/)[1] !== "off") };
          if (word === "leaks")
            return { text: ctx.sessionKey ? await leaks(p, ctx.sessionKey, boxFor(ctx.sessionKey, ctx.config.agents?.defaults?.workspace))
                                          : "I could not tell which chat this is." };
          return { text: HELP };
        } catch (error) {
          return { text: `Clamp hit a problem: ${String(error.stderr || error.message).trim().slice(0, 300)}` };
        }
      },
    });
  },
});

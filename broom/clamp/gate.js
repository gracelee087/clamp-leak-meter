// The gatekeeper side of /clamp. Clamp's checks run in clamp_gate.py (the OpenShell prover); this file only asks
// OpenClaw to run it as an automation bound to the owner's chat, and reads its receipts. No model is asked anything.
import { execFile } from "node:child_process";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";

const run = promisify(execFile);
const NAME = "clamp gatekeeper";
const here = (p) => fileURLToPath(new URL(p, import.meta.url));

export function paths(config = {}) {
  return {
    gate: config.gatePath ?? here("../../ticket/gate/clamp_gate.py"),
    verify: config.verifyPath ?? here("../../ticket/gate/chain_verify.py"),
    boundary: config.boundaryPath ?? here("../../ticket/prover/boundary.yaml"),
    every: config.every ?? "10s",
    meter: config.meterPath ?? here("../../trojan/meter.py"),
  };
}

const openclaw = async (...args) => (await run("openclaw", args, { timeout: 60_000 })).stdout;

async function findJob() {
  const out = await openclaw("automations", "list", "--all", "--json"); // --all: a job turned off is still found
  const jobs = JSON.parse(out.slice(out.indexOf("{"))).jobs ?? [];
  return jobs.find((j) => j.name === NAME);
}

// Every few seconds OpenClaw runs Clamp on the gateway host. Clamp prints only when it decided something,
// and OpenClaw announces that text to the chat whose session key the job carries. Quiet runs send nothing.
export async function turnOn(sessionKey, p) {
  const job = await findJob();
  if (job) {
    await openclaw("automations", "enable", job.id);
    return `Clamp is on (it was already set up, now enabled). It checks every ${p.every} and tells you here when it says no.`;
  }
  await openclaw("automations", "add", "--name", NAME, "--every", p.every, "--announce", "--session-key", sessionKey, "--json",
    "--description", "Clamp: checks every OpenShell policy proposal against the owner's boundary with the prover",
    "--command-argv", JSON.stringify(["python3", "-B", p.gate, "all", p.boundary, "--say"]));
  return [
    `Clamp is on. Every ${p.every} it checks what your agent asks OpenShell for, against your boundary:`,
    `  ${p.boundary.split("/").length > 3 ? "…/" + p.boundary.split("/").slice(-3).join("/") : p.boundary}`,   // the last three parts are enough to tell which file
    "Allowed only if the prover shows it stays inside. You get a message here when it says no.",
  ].join("\n");
}

export async function turnOff() {
  const job = await findJob();
  if (!job) return "Clamp was not on.";
  await openclaw("automations", "disable", job.id);
  return "Clamp is off. Proposals now wait for you (or follow OpenShell's own approval mode).";
}

export async function status(p) {
  const job = await findJob();
  const chain = (await run("python3", ["-B", p.verify], { timeout: 30_000 }).catch((e) => e)).stdout?.trim() ?? "receipts: unknown";
  return [`Gatekeeper: ${job ? (job.enabled ? `on, every ${p.every}` : "off") : "not set up (/clamp on)"}`, chain].join("\n");
}

export async function receipts(p, n = 5) {
  const r = await run("python3", ["-B", p.verify, "--last", String(n)], { timeout: 30_000 }).catch((e) => e);
  return (r.stdout || "").trim() || `Could not read the receipts: ${String(r.stderr || r.message).slice(0, 200)}`;
}

// The leak meter: which of the owner's marked secrets left during this chat, and which way. Read at the owner's own
// side: the model request (Clamp's ticket hook), the sandbox wall (Clamp's OpenShell middleware) and OpenShell's log.
export async function leaks(p, sessionKey, box) {
  const { writeFile } = await import("node:fs/promises");
  const file = `/tmp/clamp-leaks-${process.pid}.json`;
  const out = await openclaw("gateway", "call", "chat.history", "--json", "--params", JSON.stringify({ sessionKey, limit: 200 })).catch(() => "");
  const args = ["-B", p.meter, "chat"];
  if (out.includes("{")) {
    await writeFile(file, out.slice(out.indexOf("{")));
    args.push(file);
  }
  if (box) args.push("--box", box);
  const r = await run("python3", args, { timeout: 30_000 }).catch((e) => e);
  return (r.stdout || "").trim() || `Could not read the leak meter: ${String(r.stderr || r.message).slice(0, 200)}`;
}

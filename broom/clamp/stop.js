// No model is asked anything here. Every claim comes from OpenShell.
import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { promisify } from "node:util";

const run = promisify(execFile);
const openshell = async (...args) => (await run("openshell", args, { timeout: 90_000 })).stdout;
const sha = (text) => createHash("sha256").update(text).digest("hex");

// Same naming rule as OpenClaw 2026.12.15 with sandbox scope "session".
export function boxFor(sessionKey, workspace = join(homedir(), ".openclaw", "workspace")) {
  const hash = sha(`${sessionKey}:workspace:${sha(workspace).slice(0, 32)}`).slice(0, 20);
  return `oc-${BigInt(`0x${hash}`).toString(36).padStart(16, "0")}`;
}

// Lists (and with "kill" ends) every process in the sandbox except OpenShell's own two and this script.
const SWEEP = `
keeper=
for p in $(ls /proc | grep -E '^[0-9]+$' | sort -n); do
  if [ "$p" = 1 ] || [ "$p" = $$ ]; then continue; fi
  state=$(sed -n 's/^State:[[:space:]]*\\(.\\).*/\\1/p' /proc/$p/status 2>/dev/null)
  if [ -z "$state" ] || [ "$state" = Z ]; then continue; fi
  cmd=$(tr '\\0' ' ' < /proc/$p/cmdline 2>/dev/null | tr '\\n' ' ' | cut -c1-100)
  if [ -z "$keeper" ] && [ "$cmd" = "sleep infinity " ]; then keeper=$p; continue; fi
  if [ "$1" = kill ]; then kill -KILL "$p" 2>/dev/null; fi
  echo "$p $cmd"
done`;

async function sweep(box, mode) {
  const out = await openshell("sandbox", "exec", "-n", box, "--", "sh", "-c", `${SWEEP}\necho swept`, "clamp", mode);
  const lines = out.trim().split("\n");
  if (lines.pop() !== "swept") throw new Error("the look inside the sandbox did not finish");
  return lines;
}

async function closeNetwork(box) {
  const { policy } = JSON.parse(await openshell("policy", "get", "--base", "-o", "json", box));
  const dir = await mkdtemp(join(tmpdir(), "clamp-"));
  try {
    const file = join(dir, "closed.yaml"); // JSON is valid YAML
    await writeFile(file, JSON.stringify({ version: 1, ...policy, network_policies: {} }));
    await openshell("policy", "set", "--policy", file, "--wait", box);
  } finally {
    await rm(dir, { recursive: true });
  }
  const now = JSON.parse(await openshell("policy", "get", "--full", "-o", "json", box));
  return Object.keys(now.policy.network_policies ?? {}).length === 0;
}

export async function reallyStop(box) {
  const began = Date.now();
  const result = { box, networkClosed: false, ended: [], left: null, problems: [] };
  try {
    result.networkClosed = await closeNetwork(box);
  } catch (error) {
    result.problems.push(`closing the network: ${String(error.stderr || error.message).trim().slice(0, 200)}`);
  }
  try {
    for (let round = 0; round < 5; round++) {
      const found = await sweep(box, "kill");
      if (!found.length) break;
      result.ended.push(...found);
    }
    await new Promise((done) => setTimeout(done, 2000));
    result.left = await sweep(box, "look");
  } catch (error) {
    result.problems.push(`looking inside: ${String(error.stderr || error.message).trim().slice(0, 200)}`);
  }
  result.stopped = result.networkClosed && result.left?.length === 0;
  result.seconds = (Date.now() - began) / 1000;
  return result;
}

export function report(r) {
  const lines = [
    r.stopped ? "STOPPED, and checked." : "NOT CONFIRMED. Treat it as still running.",
    `Network: ${r.networkClosed ? "closed" : "NOT confirmed closed"}`,
    `Ended: ${r.ended.length} process(es)${r.ended.length ? "\n  " + r.ended.join("\n  ") : ""}`,
    `Still running on a second look: ${r.left ? r.left.length : "unknown"}`,
    ...r.problems.map((p) => `Problem while ${p}`),
    `Took ${r.seconds.toFixed(1)} s. Start a new chat to get a fresh sandbox.`,
  ];
  return lines.join("\n");
}

// Also usable without the chat: node stop.js <session key>
// (no top-level await: OpenClaw loads plugins with require(), which refuses modules that use it)
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  reallyStop(boxFor(process.argv[2])).then((result) => {
    console.log(process.argv[3] === "--json" ? JSON.stringify(result) : report(result));
    process.exitCode = result.stopped ? 0 : 1;
  });
}

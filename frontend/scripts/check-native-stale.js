/**
 * Warn when ios/ is stale relative to the config-plugin inputs that generate it.
 *
 * Why this exists: `ios/` is gitignored (.gitignore:40) and owned by `expo prebuild`
 * + CocoaPods, so `git pull` can never update it. A pull that changes a config plugin
 * or a pod patch lands the SOURCE of a native fix while the generated project keeps
 * the old behavior — silently. That is not hypothetical: #432 shipped a patch that
 * stops the Hume SDK aborting the process on a mic-less device (every simulator), and
 * a native project generated before it kept crashing on the orb tap with the fix
 * sitting unapplied on disk. The symptom reads as a product bug, not staleness.
 *
 * So: hash the inputs prebuild consumes, stamp the hash into ios/ when prebuild runs,
 * and compare on every Metro start. Mismatch = you need to re-prebuild.
 *
 * Warn-only by default — a false positive must never block a dev server. `--strict`
 * exits 1 for CI. `--update` writes the stamp (called by the prebuild npm scripts).
 *
 * The stamp lives INSIDE ios/ on purpose: `prebuild --clean` deletes the directory,
 * which correctly resets the guard to "unknown" rather than leaving a stamp that
 * describes a project that no longer exists.
 */

const fs = require("fs");
const path = require("path");
const crypto = require("crypto");

const ROOT = path.resolve(__dirname, "..");
const IOS_DIR = path.join(ROOT, "ios");
const STAMP = path.join(IOS_DIR, ".prebuild-stamp");

/** Files whose content changes require a re-prebuild (and usually a pod install). */
function collectInputs() {
  const inputs = [];

  for (const rel of ["app.config.js", "package.json"]) {
    const abs = path.join(ROOT, rel);
    if (fs.existsSync(abs)) inputs.push(abs);
  }

  // Local expo modules: the plugin that injects Podfile hooks, the pod patches it
  // applies, podspecs, module config, and native sources. Deliberately EXCLUDES
  // src/*.ts and index.ts — those are JS, they hot-reload, they need no prebuild.
  const modulesDir = path.join(ROOT, "modules");
  if (fs.existsSync(modulesDir)) {
    walk(modulesDir, (abs) => {
      const rel = path.relative(ROOT, abs);
      const isNative =
        rel.endsWith("app.plugin.js") ||
        rel.endsWith("expo-module.config.json") ||
        rel.endsWith(".podspec") ||
        rel.includes(`${path.sep}patches${path.sep}`) ||
        rel.includes(`${path.sep}ios${path.sep}`);
      if (isNative) inputs.push(abs);
    });
  }

  return inputs.sort();
}

function walk(dir, onFile) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const abs = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "node_modules" || entry.name === "build") continue;
      walk(abs, onFile);
    } else if (entry.isFile()) {
      onFile(abs);
    }
  }
}

/** Per-file hashes, so a mismatch can name what actually moved. */
function hashInputs(files) {
  const perFile = {};
  const combined = crypto.createHash("sha256");
  for (const abs of files) {
    const rel = path.relative(ROOT, abs);
    const h = crypto.createHash("sha256").update(fs.readFileSync(abs)).digest("hex");
    perFile[rel] = h;
    combined.update(`${rel}:${h}\n`);
  }
  return { digest: combined.digest("hex"), perFile };
}

function readStamp() {
  if (!fs.existsSync(STAMP)) return null;
  try {
    return JSON.parse(fs.readFileSync(STAMP, "utf8"));
  } catch {
    return null; // corrupt stamp reads as "unknown", never as "fresh"
  }
}

function writeStamp(current) {
  if (!fs.existsSync(IOS_DIR)) return false;
  fs.writeFileSync(
    STAMP,
    `${JSON.stringify({ digest: current.digest, perFile: current.perFile }, null, 2)}\n`,
  );
  return true;
}

const YELLOW = "\x1b[33m";
const BOLD = "\x1b[1m";
const RESET = "\x1b[0m";

function banner(lines) {
  const width = Math.max(...lines.map((l) => stripAnsi(l).length));
  const bar = "─".repeat(width + 2);
  console.warn(`\n${YELLOW}┌${bar}┐`);
  for (const line of lines) {
    const pad = " ".repeat(width - stripAnsi(line).length);
    console.warn(`${YELLOW}│ ${RESET}${line}${pad}${YELLOW} │`);
  }
  console.warn(`${YELLOW}└${bar}┘${RESET}\n`);
}

function stripAnsi(s) {
  // eslint-disable-next-line no-control-regex
  return s.replace(/\x1b\[[0-9;]*m/g, "");
}

function check({ update = false, strict = false, quiet = false } = {}) {
  // No ios/ at all: nothing is stale. `expo run:ios` prebuilds from scratch anyway.
  if (!fs.existsSync(IOS_DIR)) return 0;

  const current = hashInputs(collectInputs());

  if (update) {
    const ok = writeStamp(current);
    if (ok && !quiet) console.log("native prebuild stamp updated");
    return 0;
  }

  const stamp = readStamp();

  if (!stamp) {
    if (!quiet) {
      banner([
        `${BOLD}Native project state unknown${RESET}`,
        "",
        "ios/ exists but has no prebuild stamp, so it may predate a",
        "config-plugin or pod-patch change that git delivered.",
        "",
        `Stamp it:   ${BOLD}npm run prebuild${RESET}`,
      ]);
    }
    return strict ? 1 : 0;
  }

  if (stamp.digest === current.digest) return 0;

  const changed = [];
  for (const [rel, h] of Object.entries(current.perFile)) {
    if (stamp.perFile?.[rel] !== h) changed.push(rel);
  }
  for (const rel of Object.keys(stamp.perFile || {})) {
    if (!(rel in current.perFile)) changed.push(`${rel} (removed)`);
  }

  if (!quiet) {
    banner([
      `${BOLD}ios/ is STALE — native inputs changed since the last prebuild${RESET}`,
      "",
      ...changed.slice(0, 8).map((f) => `  • ${f}`),
      ...(changed.length > 8 ? [`  • …and ${changed.length - 8} more`] : []),
      "",
      "git cannot update ios/ — it is gitignored and generated.",
      "Until you re-prebuild, the app runs the OLD native code.",
      "",
      `Fix:  ${BOLD}npx expo prebuild --clean -p ios && npx expo run:ios${RESET}`,
      "",
      "If pod install fails on encoding, prefix it with",
      "LANG=en_US.UTF-8.",
    ]);
  }

  return strict ? 1 : 0;
}

module.exports = { check };

if (require.main === module) {
  const argv = process.argv.slice(2);
  process.exit(
    check({
      update: argv.includes("--update"),
      strict: argv.includes("--strict"),
      quiet: argv.includes("--quiet"),
    }),
  );
}

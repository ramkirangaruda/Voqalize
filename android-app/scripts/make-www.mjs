// Builds android-app/www: the pages the APK carries inside it.
// For now that is the phone test page; the full driver app joins it later.
import { build } from "esbuild";
import { cpSync, mkdirSync, rmSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, "..");
const frontend = resolve(root, "..", "frontend", "static");
const www = resolve(root, "www");

rmSync(www, { recursive: true, force: true });
mkdirSync(www, { recursive: true });
cpSync(resolve(root, "spike", "index.html"), resolve(www, "index.html"));
await build({ entryPoints: [resolve(root, "spike", "spike.js")], bundle: true, format: "esm", minify: true, target: "es2020", outfile: resolve(www, "spike.js"), external: ["./agent.js"] });
// The shared voice client and Agent class come from the web app, unchanged.
await build({ entryPoints: [resolve(frontend, "agent.js")], bundle: false, format: "esm", outfile: resolve(www, "agent.js") });
mkdirSync(resolve(www, "vendor"), { recursive: true });
cpSync(resolve(frontend, "vendor", "voice.js"), resolve(www, "vendor", "voice.js"));
console.log("www built");

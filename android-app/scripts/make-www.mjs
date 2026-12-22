// Builds android-app/www: everything the APK carries inside it.
//
//   index.html      start screen: server address, truck, language
//   driver.html     the driver screen (the same page the website serves), plus native.js
//   fleet.html      the fleet screen
//   phonetest.html  the phone test page (GPS, microphone, voice, phone voices)
//   static/…        the website's scripts, styles and the Voqalize voice client
import { build } from "esbuild";
import { cpSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, "..");
const frontend = resolve(root, "..", "frontend");
const www = resolve(root, "www");

rmSync(www, { recursive: true, force: true });
mkdirSync(resolve(www, "static"), { recursive: true });

// The website's own files, unchanged.
cpSync(resolve(frontend, "static"), resolve(www, "static"), { recursive: true });

// Pages: links that the server answers at "/fleet" become files here.
const page = (name, extra = (s) => s) => {
  let s = readFileSync(resolve(frontend, name), "utf8");
  s = s.replaceAll('href="/"', 'href="index.html"');
  writeFileSync(resolve(www, name), extra(s));
};
const withNative = (s) => s.replace(/(<script type="module" src="\/static\/(?:driver|fleet)\.js)/, '<script type="module" src="/static/native.js"></script>\n$1');
page("driver.html", withNative);
page("fleet.html", withNative);

cpSync(resolve(root, "app", "index.html"), resolve(www, "index.html"));
cpSync(resolve(root, "spike", "index.html"), resolve(www, "phonetest.html"));
const t = readFileSync(resolve(www, "phonetest.html"), "utf8").replace('src="spike.js"', 'src="phonetest.js"');
writeFileSync(resolve(www, "phonetest.html"), t);

const common = { bundle: true, format: "esm", minify: true, target: "es2020" };
await build({ ...common, entryPoints: [resolve(root, "app", "native.js")], outfile: resolve(www, "static", "native.js") });
await build({ ...common, entryPoints: [resolve(root, "spike", "spike.js")], outfile: resolve(www, "phonetest.js"), external: ["/static/agent.js"] });
console.log("www built");

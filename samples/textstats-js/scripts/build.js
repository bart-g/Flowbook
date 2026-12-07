// Build step: check the syntax of every .js file under src/ and test/ with `node --check`.
// JavaScript has no compile step here; this is the fastest check that every file parses.
import { readdirSync } from "node:fs";
import { join } from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const root = join(fileURLToPath(import.meta.url), "..", "..");

function jsFiles(dir) {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return jsFiles(path);
    return entry.name.endsWith(".js") ? [path] : [];
  });
}

const files = ["src", "test"].flatMap((dir) => jsFiles(join(root, dir)));
let failed = 0;
for (const file of files) {
  const result = spawnSync(process.execPath, ["--check", file], { encoding: "utf8" });
  if (result.status !== 0) {
    failed += 1;
    process.stderr.write(result.stderr);
  }
}
console.log(`checked ${files.length} files, ${failed} failed`);
process.exitCode = failed === 0 ? 0 : 1;

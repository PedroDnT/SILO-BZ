// Parse CLI options with the same definitions as the npm executable on PATH.
// This only parses arguments. It does not load npm's config or run a command.
const { readFileSync, realpathSync } = require("node:fs");
const { createRequire } = require("node:module");

const npmRequire = createRequire(realpathSync(process.argv[2]));
let npmOptions;
try {
  npmOptions = npmRequire("@npmcli/config/lib/definitions");
} catch (error) {
  if (error.code !== "MODULE_NOT_FOUND" && error.code !== "ERR_PACKAGE_PATH_NOT_EXPORTED") {
    throw error;
  }
  // Older npm versions keep the same definitions in the CLI package.
  npmOptions = npmRequire("../lib/utils/config");
}
const types = Object.fromEntries(
  Object.entries(npmOptions.definitions).map(([name, definition]) => [name, definition.type]),
);
const args = JSON.parse(readFileSync(0, "utf8"));
const parse = npmRequire("nopt");
const options = parse(types, npmOptions.shorthands, ["node", "npm", ...args]);
process.stdout.write(JSON.stringify({
  command: options.argv.remain[0],
  prefix: options.prefix,
  globalInstall: options.global === true || options.location === "global",
}));

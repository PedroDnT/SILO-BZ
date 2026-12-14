// Offline fixture generator. Uses recorded gateway envelopes and the checked-out
// serializers. The resulting MCP blocks are reconstructed, not historical wire logs.
import { readFileSync } from "node:fs";
import { json } from "../supabase/functions/silo-api/envelope.ts";
import { callTool } from "../supabase/functions/silo-mcp-v2/tools.ts";

const [resultsPath, profile] = process.argv.slice(2);
const record = JSON.parse(readFileSync(resultsPath, "utf8"));
const fixtures = {};
for (const entry of record.cases.filter(({ id }) => id === "Q5" || id === "Q9")) {
  fixtures[entry.id] = [];
  for (const { name, arguments: args, result_json: envelope } of entry.tool_events) {
    if (envelope === undefined) continue;
    const result = await callTool(name, args, {
      env: () => undefined,
      gateway: async () => json(200, envelope),
    });
    if (result.isError) throw new Error(result.content[0].text);
    if (profile === "--pretty-control") result.content[0].text = JSON.stringify(envelope, null, 2);
    fixtures[entry.id].push(result);
  }
}
console.log(JSON.stringify(fixtures));

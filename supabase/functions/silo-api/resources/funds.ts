import type { Envelope } from "../envelope.ts";
import type { ParsedRequest } from "../params.ts";
import type { CallContext } from "../postgrest.ts";
import { RESOURCES_BY_NAME } from "../registry.ts";
import { runKind } from "./run.ts";

const FUNDS = RESOURCES_BY_NAME.get("funds")!;

export async function funds(
  req: ParsedRequest,
  ctx: CallContext,
): Promise<Envelope> {
  const result = await runKind(FUNDS, req, ctx);
  if (
    (req.kind === "performance" || req.kind === "scorecard") &&
    result.data.length > 0 &&
    result.data.every((row) =>
      typeof row === "object" && row !== null &&
      "method_version" in row && row.method_version === "1"
    )
  ) {
    result.meta.fund_return_basis = "quota_value";
  }
  return result;
}

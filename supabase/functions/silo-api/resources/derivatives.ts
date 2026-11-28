// silo-api resource `derivatives`: options, termo and futures.
//
// kind chain -> api.option_chain (id = option prefix), history ->
// api.option_history, exercises -> api.option_exercises, termo ->
// api.termo_history, futures -> api.future_series, futures_curve ->
// api.future_curve (id = root, default DI1), di_settlement -> the
// api.di_settlement view (a GET through callView, newest first). Default
// window: 1 year back from `to` (or today, UTC-3). B3 codes are upper case,
// so id is sent upper case.
//
// option_chain and option_exercises refuse (22023) above their tier ceiling
// since #1119 (catalog v91); before, they cut there without saying so. The
// gateway sends no p_limit, so the SQL serves the whole match or refuses it.
// chain is one call served in pages: its refusal is over_limit (tier_cap).
// exercises walks date windows (#1059): its tier-ceiling refusal is marked a
// row cap, so the walk halves the window, and only a single day still over
// the ceiling is refused. Never a silent trim.
//
// Rollout: apply the analytical SQL (v91) BEFORE this gateway is deployed.
// The old SQL defaults option_chain to a 100-row head, which this gateway
// would serve as if it were the whole chain.

import { ApiError } from "../errors.ts";
import type { Envelope } from "../envelope.ts";
import type { ParsedRequest } from "../params.ts";
import type { CallContext } from "../postgrest.ts";
import { RESOURCES_BY_NAME } from "../registry.ts";
import { type Row, runKind } from "./run.ts";

const DERIVATIVES = RESOURCES_BY_NAME.get("derivatives")!;

/** The functions whose tier-ceiling refusal a date-window walk may halve. */
const HALVES_ON_TIER_CAP = new Set(["option_exercises"]);

export function derivatives(req: ParsedRequest, ctx: CallContext): Promise<Envelope> {
  return runKind(DERIVATIVES, req, ctx, {
    prepare: (_kind, _plan, values) => (typeof values.id === "string" ? { ...values, id: values.id.toUpperCase() } : values),
    error: (plan, e) => {
      if (HALVES_ON_TIER_CAP.has(plan.endpoint) && e instanceof ApiError && e.reason === "tier_cap") e.reason = "row_cap";
      return e;
    },
  });
}

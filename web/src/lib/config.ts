// Public values only. The project URL and the publishable key are printed in
// the public docs and in dashboard/static/signin.html; they grant nothing
// beyond the anonymous tier.
export const SUPABASE_URL = "https://zcjbtpxuhdekpwcxmepn.supabase.co";
export const SUPABASE_PUBLISHABLE_KEY = "sb_publishable__yfFQsykAglrvc9GS6_PYw_B24ex437";

/** The live API v2. The server route calls it; so does the browser in direct mode. */
export const UPSTREAM_API_BASE =
  process.env.NEXT_PUBLIC_SILO_API_BASE ?? `${SUPABASE_URL}/functions/v1/silo-api/v2`;

/**
 * Server mode: the browser calls this site's own /api/v2 route, which calls
 * the API with the server-only integration key (Pro tier) and lets the CDN
 * cache the answers. Turn it on only after SILO_INTEGRATION_KEY is set.
 * Off: the browser calls the API directly with the visitor's own token.
 */
export const VIA_SERVER = process.env.NEXT_PUBLIC_SILO_VIA_SERVER === "1";

export const API_BASE = VIA_SERVER ? "/api/v2" : UPSTREAM_API_BASE;

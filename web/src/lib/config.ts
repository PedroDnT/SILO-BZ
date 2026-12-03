// Public values only. The project URL and the publishable key are printed in
// the public docs and in dashboard/static/signin.html; they grant nothing
// beyond the anonymous tier.
export const SUPABASE_URL = "https://zcjbtpxuhdekpwcxmepn.supabase.co";
export const SUPABASE_PUBLISHABLE_KEY = "sb_publishable__yfFQsykAglrvc9GS6_PYw_B24ex437";
export const API_BASE =
  process.env.NEXT_PUBLIC_SILO_API_BASE ?? `${SUPABASE_URL}/functions/v1/silo-api/v2`;

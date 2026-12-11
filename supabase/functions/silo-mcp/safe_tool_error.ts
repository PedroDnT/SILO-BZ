// Credential, URL, and JWT redacting error wrapper for silo-mcp tools.
//
// Strips Postgres connection strings, Supabase host URLs, Bearer tokens, JWTs,
// and API/secret key assignments before returning a safe MCP `isError: true`
// payload. Preserves safe domain error codes (e.g. SILO_ROW_CAP_EXCEEDED, 22023).

export interface SafeToolErrorResult {
  content: { type: "text"; text: string }[];
  isError: true;
  [key: string]: unknown;
}

const REDACTION_PATTERNS: ReadonlyArray<[RegExp, string]> = [
  [/postgres(?:ql)?:\/\/[^\s'"<>]+/gi, "[REDACTED_POSTGRES_URL]"],
  [/https?:\/\/[a-z0-9-]+\.supabase\.(?:co|in|net)(?:\/[^\s'"<>]*)?/gi, "[REDACTED_SUPABASE_URL]"],
  [/\bBearer\s+[A-Za-z0-9\-._~+/]+=*/gi, "Bearer [REDACTED]"],
  [/\beyJ[A-Za-z0-9_-]{6,}\.[A-Za-z0-9_-]{6,}(?:\.[A-Za-z0-9_-]*)?/g, "[REDACTED_JWT]"],
  [/\bsb_(?:publishable|secret)_[A-Za-z0-9_-]+/g, "[REDACTED_KEY]"],
  [/\bsbp_[A-Za-z0-9_-]+/g, "[REDACTED_KEY]"],
  [
    /\b(apikey|api[_-]?key|x-api-key|authorization|password|passwd|secret|access[_-]?token|service[_-]?role[_-]?key)(\s*[:=]\s*)(['"]?)[^\s'",;&}]+\3/gi,
    "$1$2[REDACTED]",
  ],
];

export function redactSensitiveText(text: string): string {
  let out = text;
  for (const [pattern, replacement] of REDACTION_PATTERNS) {
    out = out.replace(pattern, replacement);
  }
  return out;
}

export function safeToolError(err: unknown, context?: string): SafeToolErrorResult {
  const raw = err instanceof Error ? err.message : String(err);
  const redacted = redactSensitiveText(raw);
  const prefix = context ? `${redactSensitiveText(context)}: ` : "";
  return {
    content: [{ type: "text", text: `${prefix}${redacted}` }],
    isError: true,
  };
}

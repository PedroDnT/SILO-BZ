"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useAuth } from "@/lib/auth";
import { VIA_SERVER } from "@/lib/config";
import { CommandPalette, useCommandPalette } from "./CommandPalette";

const NAV = [
  { href: "/", label: "Overview" },
  { href: "/rates", label: "Rates and macro" },
];

export function SiteHeader() {
  const pathname = usePathname();
  const { session, ready, signIn, signOut } = useAuth();
  const palette = useCommandPalette();

  return (
    <header className="sticky top-0 z-30 border-b border-rule bg-paper">
      <div className="mx-auto flex h-14 max-w-7xl items-center gap-6 px-4 sm:px-7">
        <Link href="/" className="text-xl font-medium tracking-tight">
          SILO
        </Link>
        <nav className="hidden gap-5 font-mono text-xs sm:flex" aria-label="Main">
          {NAV.map((n) => (
            <Link
              key={n.href}
              href={n.href}
              aria-current={pathname === n.href ? "page" : undefined}
              className="text-ink-3 hover:text-ink aria-[current=page]:text-ink aria-[current=page]:underline underline-offset-4"
            >
              {n.label}
            </Link>
          ))}
        </nav>
        <button
          type="button"
          onClick={palette.open}
          className="ml-auto flex h-9 w-full max-w-xs items-center gap-2 bg-field px-3 text-left font-mono text-xs text-ink-3 hover:bg-field-hover"
          aria-label="Search for a share, company or fund"
        >
          <span className="flex-1 truncate">Search a share, company or fund</span>
          <kbd className="hidden bg-paper px-1.5 py-0.5 text-[10px] sm:inline">⌘K</kbd>
        </button>
        {ready &&
          !VIA_SERVER &&
          (session ? (
            <button type="button" onClick={signOut} className="font-mono text-xs text-ink-3 underline underline-offset-4 hover:text-ink">
              Sign out
            </button>
          ) : (
            <button type="button" onClick={signIn} className="whitespace-nowrap bg-ink px-3 py-2 font-mono text-xs text-paper hover:opacity-90">
              Sign in
            </button>
          ))}
      </div>
      <CommandPalette {...palette} />
    </header>
  );
}

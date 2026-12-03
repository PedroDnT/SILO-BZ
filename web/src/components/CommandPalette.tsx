"use client";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { fetchRows, qs } from "@/lib/api";
import { VIA_SERVER } from "@/lib/config";
import { useAuth } from "@/lib/auth";
import { hrefFor, labelFor, type SearchHit } from "@/lib/entities";

export function useCommandPalette() {
  const [isOpen, setOpen] = useState(false);
  const open = useCallback(() => setOpen(true), []);
  const close = useCallback(() => setOpen(false), []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((o) => !o);
      } else if (e.key === "/" && !(e.target instanceof HTMLInputElement) && !(e.target instanceof HTMLTextAreaElement)) {
        e.preventDefault();
        setOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  return { isOpen, open, close };
}

const searchCache = new Map<string, SearchHit[]>();

export function CommandPalette({ isOpen, close }: { isOpen: boolean; open: () => void; close: () => void }) {
  if (!isOpen) return null;
  // Mounted only while open, so every opening starts empty.
  return <Palette close={close} />;
}

function Palette({ close }: { close: () => void }) {
  const router = useRouter();
  const { session } = useAuth();
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const [, setTick] = useState(0);
  const [failed, setFailed] = useState<{ term: string; message: string } | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const term = q.trim();
  const termKey = term.toLowerCase();

  useEffect(() => {
    input.current?.focus();
  }, []);

  // Each search is one API request, and anonymous visitors have 10 a minute,
  // so wait for a pause in typing and remember every answer.
  useEffect(() => {
    if (term.length < 2 || searchCache.has(termKey)) return;
    const ctrl = new AbortController();
    const t = setTimeout(() => {
      fetchRows<SearchHit>(`/search${qs({ q: term })}`, VIA_SERVER ? null : (session?.access_token ?? null), { signal: ctrl.signal })
        .then((r) => {
          searchCache.set(termKey, r.rows);
          setTick((n) => n + 1);
        })
        .catch((e) => {
          if (!ctrl.signal.aborted) setFailed({ term: termKey, message: e.message });
        });
    }, 400);
    return () => {
      clearTimeout(t);
      ctrl.abort();
    };
  }, [term, termKey, session]);

  const hits = term.length >= 2 ? searchCache.get(termKey) ?? [] : [];
  const error = failed?.term === termKey ? failed.message : null;
  const status: "idle" | "loading" | "error" =
    error ? "error" : term.length >= 2 && !searchCache.has(termKey) ? "loading" : "idle";
  const current = Math.min(active, Math.max(hits.length - 1, 0));

  const go = (hit: SearchHit) => {
    const href = hrefFor(hit);
    if (!href) return;
    close();
    router.push(href);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/60 px-4 pt-[12vh]" onClick={close}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Search"
        className="w-full max-w-xl overflow-hidden border border-rule bg-panel"
        onClick={(e) => e.stopPropagation()}
      >
        <input
          ref={input}
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setActive(0);
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape") close();
            else if (e.key === "ArrowDown") {
              e.preventDefault();
              setActive((a) => Math.min(a + 1, hits.length - 1));
            } else if (e.key === "ArrowUp") {
              e.preventDefault();
              setActive((a) => Math.max(a - 1, 0));
            } else if (e.key === "Enter" && hits[current]) go(hits[current]);
          }}
          placeholder="PETR4, Petrobras, a fund name or CNPJ"
          className="w-full border-b border-rule bg-field px-4 py-4 font-mono text-sm outline-none placeholder:text-ink-3"
          aria-label="Search term"
        />
        <ul className="max-h-[50vh] overflow-y-auto py-1" role="listbox">
          {status === "loading" && hits.length === 0 && <li className="px-4 py-3 font-mono text-xs text-ink-3">Searching…</li>}
          {status === "error" && <li className="px-4 py-3 font-mono text-xs text-down">{error}</li>}
          {status === "idle" && term.length >= 2 && hits.length === 0 && (
            <li className="px-4 py-3 font-mono text-xs text-ink-3">Nothing matches “{term}”. Try a ticker or part of the name.</li>
          )}
          {hits.map((h, i) => {
            const href = hrefFor(h);
            return (
              <li
                key={`${h.id_type}:${h.id}`}
                role="option"
                aria-selected={i === current}
                onMouseEnter={() => setActive(i)}
                onClick={() => go(h)}
                className={`flex cursor-pointer items-baseline gap-3 px-4 py-2 text-sm ${i === current ? "bg-field" : ""} ${href ? "" : "opacity-50"}`}
              >
                <span className="w-14 shrink-0 font-mono text-[11px] text-ink-3">{labelFor(h)}</span>
                <span className="flex-1 truncate">{h.name}</span>
                {h.tickers && h.tickers.length > 0 && <span className="font-mono text-[11px] text-ink-2">{h.tickers.join(" ")}</span>}
              </li>
            );
          })}
        </ul>
        <p className="border-t border-rule px-4 py-2 font-mono text-[11px] text-ink-3">
          ↑↓ to move, Enter to open, Esc to close
        </p>
      </div>
    </div>
  );
}

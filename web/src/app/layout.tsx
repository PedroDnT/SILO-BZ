import type { Metadata } from "next";
import { Suspense } from "react";
import { IBM_Plex_Mono, Inter_Tight } from "next/font/google";
import { AuthProvider } from "@/lib/auth";
import { SiteHeader } from "@/components/SiteHeader";
import "./globals.css";

const interTight = Inter_Tight({ variable: "--font-inter-tight", subsets: ["latin"] });
const plexMono = IBM_Plex_Mono({ variable: "--font-plex-mono", subsets: ["latin"], weight: ["400", "500", "600"] });

export const metadata: Metadata = {
  title: "SILO",
  description: "Brazilian public market data: listed shares, funds, FIDC, rates and macro.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${interTight.variable} ${plexMono.variable} h-full antialiased`}>
      <body className="min-h-full flex flex-col">
        <AuthProvider>
          <Suspense fallback={<div className="h-14 border-b border-rule" />}>
            <SiteHeader />
          </Suspense>
          <main className="mx-auto w-full max-w-7xl flex-1 px-4 pb-20 sm:px-7">{children}</main>
        </AuthProvider>
      </body>
    </html>
  );
}

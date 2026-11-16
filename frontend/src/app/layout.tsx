import type { Metadata } from "next";
import "./globals.css";
import { Providers } from "./providers";

export const metadata: Metadata = {
  title: "XAU/USD Institutional Quantitative Trading Terminal",
  description: "Institutional Pre-Trade Decision Terminal & Risk Engine",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className="dark">
      <body className="bg-background text-slate-200 min-h-screen antialiased selection:bg-gold selection:text-black">
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}

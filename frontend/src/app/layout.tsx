import type { Metadata } from "next";
import { Cairo, Inter, JetBrains_Mono } from "next/font/google";
import { Suspense, type ReactNode } from "react";
import { Footer, Header } from "@/components/ui";
import { AuthProvider } from "@/lib/auth";
import { I18nProvider } from "@/lib/i18n";
import { THEME_INIT_SCRIPT, ThemeProvider } from "@/lib/theme";
import "./globals.css";

// next/font/google fetches at build time and self-hosts the files;
// there is no runtime request to Google Fonts from the browser.
const inter = Inter({ variable: "--font-inter", subsets: ["latin"] });
const jetbrainsMono = JetBrains_Mono({
  variable: "--font-jetbrains-mono",
  subsets: ["latin"],
});
const cairo = Cairo({
  variable: "--font-cairo",
  subsets: ["arabic", "latin"],
});

export const metadata: Metadata = {
  title: "Testify — Find where your site breaks",
  description:
    "Robot visitors misuse your site like real customers. Every bug is proven twice, with screenshots and ready-made fixes. 4 free scans.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html
      lang="en"
      dir="ltr"
      className={`${inter.variable} ${jetbrainsMono.variable} ${cairo.variable} h-full antialiased`}
      suppressHydrationWarning
    >
      <head>
        {/* Light is the default theme. This blocking script runs
            before first paint and only opts into dark when the
            saved choice is dark — no flash of wrong theme. */}
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      {/* suppressHydrationWarning: browser extensions (e.g.
          Bitdefender's bis_register / __processed_* attributes)
          mutate <body> before React hydrates; that is not app
          markup and must not raise a hydration mismatch. */}
      <body
        className="flex min-h-full flex-col bg-bg font-sans text-fg"
        suppressHydrationWarning
      >
        <ThemeProvider>
          <I18nProvider>
            <AuthProvider>
              {/* Header reads usePathname; Suspense keeps Cache
                  Components prerendering happy on dynamic routes. */}
              <Suspense
                fallback={<div className="h-16 border-b border-border" aria-hidden />}
              >
                <Header />
              </Suspense>
              {children}
              <Footer />
            </AuthProvider>
          </I18nProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}

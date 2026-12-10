import type { Metadata } from "next";
import { Auth0Shell } from "@/components/Auth0Shell";
import "./globals.css";

export const metadata: Metadata = {
  title: "Tax con Fe",
  description: "Cumplimiento tributario mensual para FF Asesoría Fiscal.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="es" className="h-full antialiased">
      <body className="min-h-full bg-zinc-50">
        <Auth0Shell>{children}</Auth0Shell>
      </body>
    </html>
  );
}

import "./globals.css";
import AppShell from "@/components/AppShell";
import { ToastProvider } from "@/components/ToastProvider";

export const metadata = {
  title: "CareVoice AI — Hospital Voice Assistant",
  description: "Modern voice AI console powered by Pipecat, LiveKit, and LangGraph.",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en" className="dark">
      <body className="font-sans antialiased">
        <ToastProvider>
          <AppShell>{children}</AppShell>
        </ToastProvider>
      </body>
    </html>
  );
}

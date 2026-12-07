import type { Metadata } from "next";
import "./globals.css";
import { Sidebar } from "@/components/Sidebar";
import { ToastProvider } from "@/components/ToastContext";
import { RouteErrorBoundary } from "@/components/RouteErrorBoundary";
import { ErrorBoundary } from "@/components/ErrorBoundary";
import { ApiKeyPromptModal } from "@/components/ApiKeyPromptModal";

export const metadata: Metadata = {
  title: "TikTok Local Automation Engine v2.0",
  description: "Quản lý, Warm-up, Kiểm duyệt và Đăng video TikTok PC Local 100%",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="vi" className="dark">
      <body className="bg-slate-950 text-slate-100 flex min-h-screen">
        <ErrorBoundary>
          <ToastProvider>
            <Sidebar />
            <main className="flex-1 ml-64 min-h-screen flex flex-col bg-slate-950 overflow-x-hidden">
              <RouteErrorBoundary>{children}</RouteErrorBoundary>
            </main>
            <ApiKeyPromptModal />
          </ToastProvider>
        </ErrorBoundary>
      </body>
    </html>
  );
}

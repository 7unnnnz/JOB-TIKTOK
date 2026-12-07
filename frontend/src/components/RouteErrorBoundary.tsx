"use client";

import React from "react";
import { usePathname } from "next/navigation";
import { ErrorBoundary } from "./ErrorBoundary";

/**
 * Tự động reset ErrorBoundary khi người dùng điều hướng sang route khác trên Next.js App Router.
 */
export function RouteErrorBoundary({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  return <ErrorBoundary key={pathname}>{children}</ErrorBoundary>;
}

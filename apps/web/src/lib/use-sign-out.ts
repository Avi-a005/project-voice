"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useCallback } from "react";

import { api } from "./api/client";

export function useSignOut() {
  const router = useRouter();
  const queryClient = useQueryClient();
  /** Ends the session, then opens `to` (the sign-in page by default). */
  return useCallback(
    async (to: string = "/login") => {
      try {
        await api.POST("/v1/auth/logout");
      } finally {
        queryClient.clear();
        router.replace(to);
      }
    },
    [queryClient, router],
  );
}

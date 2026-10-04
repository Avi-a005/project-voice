import { ApiError } from "./client";

/** Human-readable message for any thrown value. */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 429) return "Too many attempts. Please wait a moment and try again.";
    return error.message;
  }
  if (error instanceof TypeError) return "Could not reach the server. Check your connection.";
  return "Something went wrong.";
}

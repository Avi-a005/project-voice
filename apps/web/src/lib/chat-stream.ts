import { ApiError, getActiveWorkspaceId, toProblem, type ChatMessage } from "./api/client";

export type StreamEvent =
  | { event: "user"; data: { message: ChatMessage } }
  | { event: "delta"; data: { text: string } }
  | { event: "tool_call"; data: { id: string; name: string; arguments: Record<string, unknown> } }
  | {
      event: "tool_result";
      data: { id: string; name: string; status: string; duration_ms: number; execution_id: string | null };
    }
  | {
      event: "workflow";
      data: {
        ok: boolean;
        entered: { node_id: string; name: string; type: string }[];
        node: { id: string; name: string } | null;
        ended: boolean;
      };
    }
  | {
      event: "sources";
      data: { sources: { title: string; heading: string | null; chunk_id: string; similarity: number | null }[]; duration_ms: number };
    }
  | { event: "done"; data: { message: ChatMessage } }
  | { event: "error"; data: { code: string; message: string; message_id?: string } };

/** Splits a text/event-stream body into events (handles chunks split anywhere). */
export async function* readEvents(body: ReadableStream<Uint8Array>): AsyncGenerator<StreamEvent> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    buffer += decoder.decode(value, { stream: !done });
    let boundary = buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      }
      if (data.length) yield { event, data: JSON.parse(data.join("\n")) } as StreamEvent;
      boundary = buffer.indexOf("\n\n");
    }
    if (done) return;
  }
}

/** Sends a message and yields the streamed reply events. */
export async function* sendMessage(
  conversationId: string,
  content: string,
  signal?: AbortSignal,
): AsyncGenerator<StreamEvent> {
  const headers: Record<string, string> = { "content-type": "application/json" };
  const workspaceId = getActiveWorkspaceId();
  if (workspaceId) headers["x-workspace-id"] = workspaceId;
  const response = await fetch("/api/v1/conversations/" + conversationId + "/messages", {
    method: "POST",
    credentials: "same-origin",
    headers,
    body: JSON.stringify({ content }),
    signal,
  });
  if (!response.ok || !response.body) {
    let problem: unknown = null;
    try {
      problem = await response.json();
    } catch {
      problem = null;
    }
    throw new ApiError(toProblem(response.status, problem));
  }
  yield* readEvents(response.body);
}

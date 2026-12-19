import type { SSEEvent } from "@/types/events";

export const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

// Free-tier hosts can take a minute to wake; anything past this is treated as down.
const CONNECT_TIMEOUT_MS = 90_000;
// Longest silence allowed between stream chunks before giving up.
const IDLE_TIMEOUT_MS = 120_000;

export async function* streamChat(
  message: string,
  history: Array<{ role: string; content: string }> = [],
  sessionId?: string,
): AsyncGenerator<SSEEvent> {
  const controller = new AbortController();
  let timer = setTimeout(() => controller.abort(), CONNECT_TIMEOUT_MS);
  const resetIdle = () => {
    clearTimeout(timer);
    timer = setTimeout(() => controller.abort(), IDLE_TIMEOUT_MS);
  };

  let res: Response;
  try {
    res = await fetch(`${API_BASE}/api/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, history, session_id: sessionId ?? null }),
      signal: controller.signal,
    });
  } catch {
    clearTimeout(timer);
    yield {
      type: "error",
      message: "The analysis server didn't respond — it may be waking up. Try again in a minute.",
    };
    return;
  }

  if (!res.ok || !res.body) {
    clearTimeout(timer);
    yield { type: "error", message: `HTTP ${res.status}` };
    return;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  resetIdle();

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      resetIdle();
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        const trimmed = line.trim();
        if (trimmed.startsWith("data: ")) {
          const raw = trimmed.slice(6);
          try {
            const event = JSON.parse(raw) as SSEEvent;
            yield event;
            if (event.type === "done" || event.type === "error") return;
          } catch {
            // malformed JSON — skip
          }
        }
      }
    }
  } catch {
    // aborted by idle timeout or connection dropped — reported below
  } finally {
    clearTimeout(timer);
    reader.releaseLock();
  }

  // Reaching here means the stream closed without a "done" event.
  yield { type: "error", message: "Lost connection to the analysis server. Please try again." };
}

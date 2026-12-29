import { useEffect, useRef, useState } from "react";
import type { AlertItem } from "../api/client";

export type StreamConnectionState = "live" | "reconnecting";

export function useAlertStream(onAlertUpdated: (alert: AlertItem) => void): StreamConnectionState {
  const [status, setStatus] = useState<StreamConnectionState>("reconnecting");
  const handlerRef = useRef(onAlertUpdated);
  handlerRef.current = onAlertUpdated;

  useEffect(() => {
    if (typeof EventSource === "undefined") {
      setStatus("reconnecting");
      return undefined;
    }

    const es = new EventSource("/api/v1/alerts/stream", { withCredentials: true });
    es.onopen = () => setStatus("live");
    es.onerror = () => setStatus("reconnecting");
    es.addEventListener("alert_updated", (evt) => {
      try {
        const parsed = JSON.parse((evt as MessageEvent<string>).data) as AlertItem;
        handlerRef.current(parsed);
      } catch {
        // Ignore malformed SSE payload
      }
    });

    return () => {
      es.close();
    };
  }, []);

  return status;
}

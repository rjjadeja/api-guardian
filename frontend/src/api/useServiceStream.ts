import { useQueryClient } from '@tanstack/react-query';
import { useEffect } from 'react';
import { setStreamState } from './liveness';
import { applyServerEvent, reloadService } from './liveUpdates';
import { runStream } from './stream';

/** Keeps the stream of one service open while a screen that shows its data is mounted. */
export function useServiceStream(serviceId: string | undefined) {
  const client = useQueryClient();
  useEffect(() => {
    if (!serviceId) return;
    const controller = new AbortController();
    let wasLost = false;
    void runStream({
      serviceId,
      signal: controller.signal,
      onEvent: (event) => {
        applyServerEvent(client, serviceId, event);
      },
      onState: (state) => {
        setStreamState(serviceId, state);
        if (state === 'reconnecting') wasLost = true;
        if (state === 'live' && wasLost) {
          wasLost = false;
          void reloadService(client, serviceId);
        }
      },
    });
    return () => {
      controller.abort();
      setStreamState(serviceId, null);
    };
  }, [client, serviceId]);
}

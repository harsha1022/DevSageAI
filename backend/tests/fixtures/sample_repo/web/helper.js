import { EventEmitter } from "events";

export class QueueWorker extends EventEmitter {
  enqueue(jobId) {
    this.emit("queued", jobId);
    return jobId;
  }
}

export function formatError(err) {
  return err instanceof Error ? err.message : String(err);
}

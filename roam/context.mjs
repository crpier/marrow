import { calculateContextTokens, estimateMessageTokens } from '@earendil-works/pi-ai/utils/estimate';

// Work on committed messages before the bridge clips them for display. Unlike
// the spend ledger, a measurement only describes the prefix it was made on.
export function contextUsage({ entries, before }, window) {
  let trailing = 0;
  let head;
  for (let i = entries.length - 1; i >= 0; i--) {
    const entry = entries[i];
    if (head !== undefined) {
      if (entry.id < head) break;
      if (entry.head !== undefined) continue; // older summaries aren't retained
    } else if (entry.head !== undefined) {
      head = entry.head;
    }
    const messages = entry.model ?? [];
    for (let j = messages.length - 1; j >= 0; j--) {
      const message = messages[j];
      if (message.role === 'assistant') {
        if (['error', 'aborted', 'deferred'].includes(message.stopReason)) continue;
        if (head === undefined && message.usage) {
          const measured = calculateContextTokens(message.usage);
          if (measured > 0) return { used: measured + trailing, window, estimated: trailing > 0 };
        }
      }
      trailing += estimateMessageTokens(message);
    }
  }
  // The missing prefix might contribute tokens. Don't present a partial sum.
  const gap = before !== undefined && (head === undefined || before >= head);
  return { used: gap ? null : trailing, window, estimated: !gap && trailing > 0 };
}

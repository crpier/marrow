import assert from 'node:assert/strict';
import test from 'node:test';
import { contextUsage } from './context.mjs';

const answer = { id: 2, model: [{ role: 'assistant', content: [{ type: 'text', text: 'one' }],
  usage: { totalTokens: 700 }, stopReason: 'stop' }] };
const question = { id: 3, model: [{ role: 'user', content: '1234567' }] };

test('use the last committed context, not cumulative spend or an aborted response', () => {
  const aborted = { id: 4, model: [{ ...answer.model[0], usage: { totalTokens: 900 }, stopReason: 'aborted' }] };
  assert.deepEqual(contextUsage({ before: 1, entries: [answer] }, 8192),
    { used: 700, window: 8192, estimated: false });
  assert.deepEqual(contextUsage({ before: 1, entries: [answer, question, aborted] }, null),
    { used: 702, window: null, estimated: true });
  assert.equal(contextUsage({ before: 2, entries: [question] }, 8192).used, null);
});

test('compaction invalidates old usage; estimate summary and retained messages only', () => {
  const summary = { id: 4, head: 3, model: [{ role: 'user', content: 'abc' }] };
  assert.deepEqual(contextUsage({ entries: [answer, question, summary] }, 8192),
    { used: 3, window: 8192, estimated: true });
  assert.equal(contextUsage({ before: 3, entries: [summary] }, 8192).used, null);
});

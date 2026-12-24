import { createInterface } from 'node:readline/promises';
import { Writable } from 'node:stream';
import { request } from 'node:http';

const path = '/_pi-roam/sign-in/link/';

async function prompt() {
  if (!process.stdin.isTTY) throw new Error('Sign in from an interactive terminal.');
  console.error('In local Pi Roam: Your settings → Sign-ins and security → Sign in another device.');
  process.stderr.write('Paste the one-time link for another browser on this device (hidden): ');
  const output = new Writable({ write(_chunk, _encoding, done) { done(); } });
  const terminal = createInterface({ input: process.stdin, output, terminal: true, historySize: 0 });
  const abort = new AbortController();
  terminal.once('SIGINT', () => abort.abort());
  terminal.once('close', () => abort.abort());
  try { return (await terminal.question('', { signal: abort.signal })).trim(); }
  finally { terminal.close(); process.stderr.write('\n'); }
}

// Pin even localhost to IPv4 loopback; no proxy, redirect, query or caller-supplied path.
function redeem(port, token) {
  return new Promise((resolve, reject) => {
    const req = request({
      hostname: '127.0.0.1', port, path, method: 'POST', agent: false,
      signal: AbortSignal.timeout(10000),
      headers: { 'content-type': 'application/json', 'user-agent': 'Marrow' },
    }, response => {
      let body = '';
      response.setEncoding('utf8');
      response.on('error', reject);
      response.on('data', chunk => {
        body += chunk;
        if (body.length > 65536) response.destroy(new Error('Unexpected sign-in response'));
      });
      response.on('end', () => {
        try {
          const answer = JSON.parse(body);
          if (response.statusCode === 200 && typeof answer.token === 'string' && answer.token) {
            return resolve({ port, token: answer.token });
          }
        } catch { /* Never print an answer or link. */ }
        reject(new Error('Device link refused'));
      });
    });
    req.on('error', reject);
    req.end(JSON.stringify({ token }));
  });
}

export async function login() {
  return redeemLink(await prompt());
}

export async function redeemLink(input) {
  const url = URL.canParse(input) ? new URL(input) : null;
  if (!url || url.protocol !== 'http:' || !['127.0.0.1', 'localhost'].includes(url.hostname) ||
      url.username || url.password || url.search || url.pathname !== path || !url.hash || url.port === '0') {
    throw new Error('Expected a local Pi Roam device link, not an owner link, invite or public address.');
  }
  try { return await redeem(Number(url.port || 80), url.hash.slice(1)); }
  catch { throw new Error('Sign-in failed. Check Pi Roam is running and make a fresh device link.'); }
}

// Use the contracts shipped with the local Roam installation. Do not install
// into, or write a package lock inside, the server's own dependency directory.
import { lstat, mkdir, readFile, readlink, realpath, symlink } from 'node:fs/promises';
import { homedir } from 'node:os';
import { dirname, join, resolve } from 'node:path';

const source = resolve(process.argv[2] ?? join(homedir(), '.local/share/pi/install/current'), 'node_modules');
const modules = join(import.meta.dirname, 'node_modules');
const { peerDependencies } = JSON.parse(await readFile(new URL('package.json', import.meta.url)));
await mkdir(modules, { recursive: true });
if (!(await lstat(modules)).isDirectory()) throw new Error('Expected a local roam/node_modules directory');
for (const [name, version] of Object.entries(peerDependencies)) {
  const packageDir = join(source, name);
  const installed = JSON.parse(await readFile(join(packageDir, 'package.json')));
  if (installed.version !== version) throw new Error(`Expected ${name} ${version}, got ${installed.version}`);
  const target = join(modules, name);
  await mkdir(dirname(target), { recursive: true });
  if (await realpath(dirname(target)) !== join(await realpath(modules), dirname(name) === '.' ? '' : dirname(name))) {
    throw new Error(`Unexpected dependency directory for ${name}`);
  }
  try { await symlink(packageDir, target); }
  catch (error) {
    if (error.code !== 'EEXIST' || await readlink(target) !== packageDir) throw error;
  }
}
console.log('Pi Roam client ready. Run node roam/client.mjs login to sign in.');

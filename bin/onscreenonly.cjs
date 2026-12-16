#!/usr/bin/env node
// Use the Python CLI shipped with this copy of the renderer. Leave the working
// directory and stdio alone for relative paths, pipelines and MCP clients.
'use strict';
const {spawn, spawnSync} = require('node:child_process');
const path = require('node:path');

if (Number(process.versions.node.split('.')[0]) < 20) {
  console.error('onscreenonly requires Node.js 20 or later.');
  process.exit(2);
}

const candidates = process.platform === 'win32'
  ? [['py', '-3'], ['python'], ['python3']]
  : [['python3'], ['python']];
const python = candidates.find(([exe, ...flags]) => {
  const check = 'import sys; sys.exit(sys.version_info < (3, 9))';
  return spawnSync(exe, [...flags, '-I', '-c', check], {stdio: 'ignore', timeout: 5000}).status === 0;
});
if (!python) {
  console.error('onscreenonly requires Python 3.9 or later on PATH.');
  process.exit(2);
}

const [exe, ...flags] = python;
const run = 'import sys; sys.path.insert(0, sys.argv.pop(1)); from onscreenonly.__main__ import main; sys.exit(main())';
const child = spawn(exe, [...flags, '-I', '-B', '-X', 'utf8', '-c', run,
  path.resolve(__dirname, '..'), ...process.argv.slice(2)], {
  stdio: 'inherit',
  env: {...process.env, ONSCREENONLY_NODE: process.execPath},
});
for (const signal of ['SIGINT', 'SIGTERM']) {
  process.once(signal, () => child.kill(signal));
}
child.on('error', err => {
  console.error('Could not run onscreenonly:', err.message);
  process.exitCode = 2;
});
child.on('exit', (code, signal) => {
  process.exitCode = code ?? (signal === 'SIGINT' ? 130 : 143);
});

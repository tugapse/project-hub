// Rule: vendor/base-theme must exist before serving, building or testing.
//
// - Present (a symlink to a local checkout, or an earlier clone): use it as is.
// - Missing: shallow-clone "repo" at "ref" (package.json, "baseTheme").
//
// On a development machine, link a local checkout once so theme edits show up without pulling:
//   ln -s ~/Code/base-theme vendor/base-theme
//
// A clone made by this script records its ref; when "ref" changes in package.json it is cloned
// again. Symlinks are never touched.
//
// Canonical copy: base-theme/scripts/ensure-base-theme.mjs (copy it into each consuming project).
import { execFileSync } from 'node:child_process';
import { existsSync, lstatSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const { baseTheme: config } = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8'));
const target = join(root, 'vendor', 'base-theme');
const refFile = join(target, '.base-theme-ref');

function log(message) {
  console.log(`[base-theme] ${message}`);
}

function isSymlink(path) {
  try {
    return lstatSync(path).isSymbolicLink();
  } catch {
    return false;
  }
}

if (isSymlink(target)) {
  if (!existsSync(target)) {
    console.error(`[base-theme] ${target} is a broken symlink: fix it or remove it to clone.`);
    process.exit(1);
  }
  process.exit(0);
}

if (existsSync(target)) {
  const clonedRef = existsSync(refFile) ? readFileSync(refFile, 'utf8').trim() : '';
  if (clonedRef === config.ref) {
    process.exit(0);
  }
  log(`clone is at "${clonedRef || 'unknown'}", expected "${config.ref}": cloning again`);
  rmSync(target, { recursive: true, force: true });
}

mkdirSync(dirname(target), { recursive: true });
log(`not found, cloning ${config.repo} at ${config.ref}`);
execFileSync(
  'git',
  ['-c', 'advice.detachedHead=false', 'clone', '--quiet', '--depth', '1', '--branch', config.ref, config.repo, target],
  { stdio: 'inherit' },
);
writeFileSync(refFile, `${config.ref}\n`);

import { spawnSync } from 'node:child_process';

const targets = process.argv.slice(2).map(target => target === 'projects' ? 'projects/model.test.mjs' : target);
const result = spawnSync(process.execPath, ['--test', ...targets], { stdio: 'inherit' });
if (result.error) throw result.error;
process.exitCode = result.status ?? 1;

const { spawnSync } = require('node:child_process');

const minimum = Number(process.argv[2] || 20);
const result = spawnSync(process.execPath, ['--test', '--test-reporter=tap', 'tests/ui_races.cjs'], {
  encoding: 'utf8',
});
process.stdout.write(result.stdout || '');
process.stderr.write(result.stderr || '');
if (result.error) throw result.error;
if (result.status !== 0) process.exit(result.status || 1);
const match = result.stdout.match(/^# tests (\d+)$/m);
const count = match ? Number(match[1]) : 0;
console.log(`Executed ${count} DOM tests, minimum is ${minimum}`);
process.exit(count >= minimum ? 0 : 1);

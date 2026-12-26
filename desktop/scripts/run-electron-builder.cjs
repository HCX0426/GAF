const { spawnSync } = require('node:child_process');

const DEFAULT_COMPRESSION_LEVEL = '3';

function buildEnv(baseEnv = process.env) {
  const requested = String(baseEnv.ELECTRON_BUILDER_COMPRESSION_LEVEL ?? '').trim();
  const level = /^[1-9]$/.test(requested) ? requested : DEFAULT_COMPRESSION_LEVEL;
  return {
    ...baseEnv,
    ELECTRON_BUILDER_COMPRESSION_LEVEL: level,
  };
}

function run() {
  const cli = require.resolve('electron-builder/cli.js');
  const env = buildEnv();
  const startedAt = Date.now();
  console.log(
    `[builder] NSIS 7z compression level=${env.ELECTRON_BUILDER_COMPRESSION_LEVEL}` +
      '（默认 3 速度优先；可用同名环境变量覆盖为 5/9）',
  );
  const result = spawnSync(process.execPath, [cli, ...process.argv.slice(2)], {
    stdio: 'inherit',
    env,
  });
  if (result.error) throw result.error;
  console.log(`[builder] elapsed ${((Date.now() - startedAt) / 1000).toFixed(1)}s`);
  process.exit(result.status ?? 1);
}

if (require.main === module) run();

module.exports = { DEFAULT_COMPRESSION_LEVEL, buildEnv };

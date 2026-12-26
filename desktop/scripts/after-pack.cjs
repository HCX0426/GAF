const fs = require('node:fs');
const path = require('node:path');

const REQUIRED_FILES = [
  'app/backend/manage.py',
  'app/frontend/dist/index.html',
  'app/worker/src/__main__.py',
  'app/worker/src/core/config_migrator.py',
];

function walkFiles(root, current = root, results = []) {
  for (const entry of fs.readdirSync(current, { withFileTypes: true })) {
    const fullPath = path.join(current, entry.name);
    if (entry.isDirectory()) {
      walkFiles(root, fullPath, results);
    } else if (entry.isFile()) {
      results.push(path.relative(root, fullPath).split(path.sep).join('/'));
    }
  }
  return results;
}

function findViolations(relativePath) {
  const baseName = path.posix.basename(relativePath);
  const violations = [];
  if (baseName === '.secret_key' || baseName === '.key' || baseName === 'tokens.json.enc') {
    violations.push('sensitive key/token file');
  }
  if (baseName === '.env' || baseName.startsWith('.env.')) {
    violations.push('environment file');
  }
  if (baseName.endsWith('.sqlite3') || baseName.includes('.sqlite3-')) {
    violations.push('SQLite runtime file');
  }
  if (relativePath.split('/').includes('backend_logs')) {
    violations.push('runtime log');
  }
  return violations;
}

function validatePackagedResources(resourcesDir) {
  const appDir = path.join(resourcesDir, 'app');
  const missing = REQUIRED_FILES.filter(
    (relativePath) => !fs.existsSync(path.join(resourcesDir, relativePath)),
  );
  if (missing.length > 0) {
    throw new Error(`安装包缺少运行文件: ${missing.join(', ')}`);
  }
  const bundledResources = path.join(appDir, 'resources');
  const hasDefaultPack =
    fs.existsSync(bundledResources) &&
    fs
      .readdirSync(bundledResources, { withFileTypes: true })
      .some(
        (entry) =>
          entry.isDirectory() &&
          fs.existsSync(path.join(bundledResources, entry.name, 'manifest.json')),
      );
  if (!hasDefaultPack) {
    throw new Error('安装包缺少默认资源包（app/resources/*/manifest.json）');
  }

  const allFiles = fs.existsSync(appDir) ? walkFiles(appDir) : [];
  const leaked = allFiles.flatMap((relativePath) =>
    findViolations(relativePath).map((reason) => `app/${relativePath} (${reason})`),
  );
  if (leaked.length > 0) {
    throw new Error(`安装包混入本机运行文件，拒绝发布:\n${leaked.join('\n')}`);
  }
  return allFiles.length;
}

async function afterPack(context) {
  const resourcesDir = path.join(context.appOutDir, 'resources');
  const count = validatePackagedResources(resourcesDir);
  console.log(`[package-guard] verified ${count} packaged app files`);
}

module.exports = {
  afterPack,
  default: afterPack,
  findViolations,
  validatePackagedResources,
};

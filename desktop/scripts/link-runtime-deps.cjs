const fs = require("node:fs");
const path = require("node:path");

const desktopDir = path.resolve(__dirname, "..");
const repoRoot = path.resolve(desktopDir, "..");
const manifest = JSON.parse(fs.readFileSync(path.join(desktopDir, "package.json"), "utf8"));
const hoistedRoot = path.join(repoRoot, "node_modules");
const localRoot = path.join(desktopDir, "node_modules");

for (const name of Object.keys(manifest.dependencies ?? {})) {
  const source = path.join(hoistedRoot, ...name.split("/"));
  const target = path.join(localRoot, ...name.split("/"));
  const sourceManifest = path.join(source, "package.json");
  const targetManifest = path.join(target, "package.json");

  if (fs.existsSync(targetManifest)) {
    continue;
  }
  if (!fs.existsSync(sourceManifest)) {
    throw new Error(`找不到已安装的依赖 ${name}，请先在仓库根目录执行 npm ci`);
  }

  fs.mkdirSync(path.dirname(target), { recursive: true });
  let stat = null;
  try {
    stat = fs.lstatSync(target);
  } catch {
    stat = null;
  }
  if (stat) {
    if (!stat.isSymbolicLink()) {
      throw new Error(`${target} 已存在但不是可用依赖或链接，请先清理该目录`);
    }
    fs.unlinkSync(target);
  }
  fs.symlinkSync(source, target, process.platform === "win32" ? "junction" : "dir");
  console.log(`[link-runtime-deps] ${name} -> ${source}`);
}

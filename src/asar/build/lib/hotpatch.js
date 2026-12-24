"use strict";
Object.defineProperty(exports, "__esModule", { value: true });
exports.applyHotpatch = applyHotpatch;
exports.hotpatchDir = hotpatchDir;
exports.modulesDir = modulesDir;
exports.pyrtPath = pyrtPath;
exports.hotpatchVersion = hotpatchVersion;
exports.hotpatchDiagnostics = hotpatchDiagnostics;
const electron_1 = require("electron");
const fs = require("fs");
const os = require("os");
const path = require("path");
const child_process_1 = require("child_process");

/** 沿用回声工作台 updater.ts 架构：latest.json + 原子替换 + 只升不降 + 本地回退。
 * 生效目录 <userData>/zhima-hotpatch/：
 *   - modules/  automation.bundle.js / plugin.bundle.js（inject.js 优先加载）
 *   - pyrt/     zhima-pyrt.exe（daemon.js 优先启动）
 * 清单 zhima-hotpatch.json：
 *   { "version": "1.1.319", "bundle_file": "zhima-bundle-1.1.319.zip", "pyrt_file": "zhima-pyrt-1.1.319.zip" }
 * bundle zip 内为 modules/*；pyrt zip 内为 pyrt/*。
 */
const REMOTE_BASE = "https://neijuan-center-release.app.workbuddy.host";
const REMOTE_SHARECODE = "3VEEOX5RPT";
const MANIFEST = "zhima-hotpatch.json";
const PYRT_NAME = process.platform === "win32" ? "zhima-pyrt.exe" : "zhima-pyrt";

function hotpatchDir() { return path.join(electron_1.app.getPath("userData"), "zhima-hotpatch"); }
function modulesDir() { return path.join(hotpatchDir(), "modules"); }
function pyrtPath() { return path.join(hotpatchDir(), "pyrt", PYRT_NAME); }
function hotpatchVersion() {
  try { return fs.readFileSync(path.join(hotpatchDir(), "VERSION"), "utf-8").trim() || "0.0.0"; }
  catch { return "0.0.0"; }
}
function localSourceDir() { return path.join(process.env.USERPROFILE || os.homedir(), "workbench-updates"); }
function rmrf(t) { try { fs.rmSync(t, { recursive: true, force: true }); } catch { /* ignore */ } }
function versionParts(v) { return String(v || "").split(/[^\d]+/).filter(Boolean).map(n => parseInt(n, 10) || 0); }
function isNewer(a, b) {
  const x = versionParts(a), y = versionParts(b), len = Math.max(x.length, y.length);
  for (let i = 0; i < len; i++) {
    const p = x[i] || 0, q = y[i] || 0;
    if (p !== q) return p > q;
  }
  return false;
}
function unzip(zip, dest) {
  const sysTar = path.join(process.env.SystemRoot || "C:\\Windows", "System32", "tar.exe");
  const bin = fs.existsSync(sysTar) ? sysTar : "tar";
  return new Promise((resolve, reject) => {
    child_process_1.execFile(bin, ["-xf", zip, "-C", dest], { windowsHide: true }, (err, _o, stderr) =>
      err ? reject(new Error(stderr || err.message)) : resolve());
  });
}
async function fetchRemote(file) {
  const url = `${REMOTE_BASE}/${encodeURIComponent(path.basename(file))}?sharecode=${encodeURIComponent(REMOTE_SHARECODE)}`;
  const res = await fetch(url, { signal: AbortSignal.timeout(8000) });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return Buffer.from(await res.arrayBuffer());
}
function findSub(root, name) {
  if (fs.existsSync(path.join(root, name))) return root;
  const subs = fs.readdirSync(root).filter(n => fs.statSync(path.join(root, n)).isDirectory());
  for (const n of subs) {
    const cand = path.join(root, n);
    if (fs.existsSync(path.join(cand, name))) return cand;
  }
  return null;
}
async function applyZipSub(zip, subName, dest, version, log) {
  const tmp = `${dest}.new`;
  const old = `${dest}.old`;
  try {
    rmrf(tmp);
    fs.mkdirSync(tmp, { recursive: true });
    await unzip(zip, tmp);
    const rootSub = findSub(tmp, subName);
    if (!rootSub) throw new Error(`热更包缺少 ${subName} 目录`);
    const src = path.join(rootSub, subName);
    rmrf(old);
    if (fs.existsSync(dest)) fs.renameSync(dest, old);
    fs.renameSync(src, dest);
    rmrf(old);
    rmrf(tmp);
    fs.writeFileSync(path.join(hotpatchDir(), "VERSION"), version, "utf-8");
    log(`[hotpatch] 已应用 ${version} -> ${dest}`);
    return true;
  } catch (e) {
    rmrf(tmp);
    log(`[hotpatch] 应用 ${subName} 失败: ${String(e)}`);
    return false;
  }
}
async function applyPyrtZip(zip, version, log) {
  const tmp = path.join(hotpatchDir(), "pyrt.tmp");
  try {
    rmrf(tmp); fs.mkdirSync(tmp, { recursive: true });
    await unzip(zip, tmp);
    const rootSub = findSub(tmp, "pyrt");
    if (!rootSub) throw new Error("热更包缺少 pyrt 目录");
    const srcExe = path.join(rootSub, "pyrt", PYRT_NAME);
    if (!fs.existsSync(srcExe)) throw new Error("热更包缺少 " + PYRT_NAME);
    const dest = path.join(hotpatchDir(), "pyrt");
    fs.mkdirSync(dest, { recursive: true });
    const baseDir = path.join(process.resourcesPath, "pyrt");
    for (const name of ["_internal", "bootstrap_manifest.json"]) {
      const dst = path.join(dest, name);
      if (!fs.existsSync(dst) && fs.existsSync(path.join(baseDir, name))) {
        fs.cpSync(path.join(baseDir, name), dst, { recursive: true });
      }
    }
    const dstExe = path.join(dest, PYRT_NAME);
    const tmpExe = `${dstExe}.new`;
    const oldExe = `${dstExe}.old`;
    fs.copyFileSync(srcExe, tmpExe);
    rmrf(oldExe);
    if (fs.existsSync(dstExe)) fs.renameSync(dstExe, oldExe);
    fs.renameSync(tmpExe, dstExe);
    rmrf(oldExe); rmrf(tmp);
    fs.writeFileSync(path.join(hotpatchDir(), "VERSION"), version, "utf-8");
    log(`[hotpatch] 已应用 ${version} -> ${dstExe}`);
    return true;
  } catch (e) {
    rmrf(tmp);
    log(`[hotpatch] 应用 pyrt 失败: ${String(e)}`);
    return false;
  }
}
async function applyHotpatch(log = () => {}) {
  let info = null;
  let source = "remote";
  try {
    const text = (await fetchRemote(MANIFEST)).toString("utf-8").replace(/^\uFEFF/, "").trim();
    info = JSON.parse(text);
  } catch (e) {
    log(`[hotpatch] 远程更新源不可用（${String(e)}），回退本地目录`);
  }
  if (!info) {
    const local = path.join(localSourceDir(), MANIFEST);
    if (fs.existsSync(local)) {
      try {
        info = JSON.parse(fs.readFileSync(local, "utf-8").replace(/^\uFEFF/, "").trim());
        source = "local";
      } catch (e) { log(`[hotpatch] 本地清单解析失败: ${String(e)}`); }
    }
  }
  if (!info) return { status: "no-source" };
  const target = String(info.version || "").trim();
  const current = hotpatchVersion();
  if (!target || !isNewer(target, current)) return { status: "up-to-date", current, target };
  log(`[hotpatch] 发现新版本 ${current} -> ${target}（来源 ${source}）`);
  const getZip = async (file) => {
    const name = path.basename(file);
    if (source === "remote") {
      const tmp = path.join(os.tmpdir(), `zhima-hp-${name}`);
      fs.writeFileSync(tmp, await fetchRemote(name));
      return tmp;
    }
    return path.join(localSourceDir(), name);
  };
  const cleanup = (zip) => { if (source === "remote") { try { fs.unlinkSync(zip); } catch { /* ignore */ } } };
  const bundleFile = String(info.bundle_file || info.file || "").trim();
  let bundleOk = false, pyrtOk = false;
  if (bundleFile) {
    const zip = await getZip(bundleFile);
    bundleOk = await applyZipSub(zip, "modules", modulesDir(), target, log);
    cleanup(zip);
  }
  const pyrtFile = String(info.pyrt_file || "").trim();
  if (pyrtFile) {
    const zip = await getZip(pyrtFile);
    pyrtOk = await applyPyrtZip(zip, target, log);
    cleanup(zip);
  }
  return { status: bundleOk || pyrtOk ? "applied" : "failed", from: current, to: hotpatchVersion(), bundleOk, pyrtOk };
}
function hotpatchDiagnostics() {
  return {
    dir: hotpatchDir(),
    version: hotpatchVersion(),
    modules: modulesDir(),
    pyrt: pyrtPath(),
    pyrtExists: fs.existsSync(pyrtPath()),
    remoteBase: REMOTE_BASE,
    localSource: localSourceDir(),
  };
}

'use strict';
// node --test tests/node/hotpatch.test.js
// 以 vm 加载 asar 源码（stub electron），不改动生产文件，不触发真实网络/热更。
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');

function sourcePath() {
  const candidates = [
    path.join(__dirname, '..', '..', 'src', 'asar', 'build', 'lib', 'hotpatch.js'),
    'D:/upgrade_343/asar_new/build/lib/hotpatch.js',
  ];
  for (const p of candidates) if (fs.existsSync(p)) return p;
  throw new Error('hotpatch.js not found');
}

function loadHotpatch(overrides = {}) {
  const src = fs.readFileSync(sourcePath(), 'utf8');
  const fakeFs = Object.assign({
    existsSync: () => false,
    readFileSync: () => '0.0.0',
    readdirSync: () => [],
    statSync: () => ({ isDirectory: () => false }),
    writeFileSync: () => {},
    mkdirSync: () => {},
    renameSync: () => {},
    copyFileSync: () => {},
    cpSync: () => {},
    rmSync: () => {},
  }, overrides.fs || {});
  const stubRequire = (id) => {
    if (id === 'electron') return { app: { getPath: () => overrides.userData || path.join(os.tmpdir(), 'hp-test') } };
    if (id === 'fs') return fakeFs;
    return require(id);
  };
  const moduleObj = { exports: {} };
  const sandbox = {
    module: moduleObj,
    exports: moduleObj.exports,
    require: stubRequire,
    process: { env: {}, platform: 'win32', resourcesPath: '/res' },
    Buffer,
    AbortSignal,
    fetch: overrides.fetch || (async () => { throw new Error('no network'); }),
    console,
  };
  vm.runInNewContext(src + '\n;module.exports.__pure = { versionParts, isNewer, findSub };', sandbox, { filename: 'hotpatch.js' });
  return moduleObj.exports;
}

test('versionParts / isNewer 版本比较', () => {
  const { __pure } = loadHotpatch();
  assert.deepEqual(Array.from(__pure.versionParts('1.1.352')), [1, 1, 352]);
  assert.deepEqual(Array.from(__pure.versionParts('v1.1.352-beta')), [1, 1, 352]);
  assert.equal(__pure.isNewer('1.1.352', '1.1.351'), true);
  assert.equal(__pure.isNewer('1.1.351', '1.1.352'), false);
  assert.equal(__pure.isNewer('1.1.352', '1.1.352'), false);
  assert.equal(__pure.isNewer('1.2', '1.1.999'), true);
  assert.equal(__pure.isNewer('1.1.352', '0.0.0'), true);
});

test('findSub 在 zip 解压目录内定位子目录', () => {
  const { __pure } = loadHotpatch({
    fs: {
      existsSync: (p) => p.replace(/\\/g, '/').endsWith('/nested/modules') || p.endsWith('bundle.zip'),
      readdirSync: () => ['nested'],
      statSync: () => ({ isDirectory: () => true }),
    },
  });
  assert.equal(__pure.findSub('/tmp', 'modules').replace(/\\/g, '/'), '/tmp/nested');
});

test('无远程且无本地清单 -> no-source，不抛异常', async () => {
  const hp = loadHotpatch({ fs: { existsSync: () => false } });
  const res = await hp.applyHotpatch(() => {});
  assert.equal(res.status, 'no-source');
});

test('远程清单可用但版本不新 -> up-to-date', async () => {
  const hp = loadHotpatch({
    fs: { existsSync: () => true, readFileSync: () => '1.1.352' },
    fetch: async () => ({ ok: true, status: 200, arrayBuffer: async () => Buffer.from(JSON.stringify({ version: '1.1.352' })) }),
  });
  const res = await hp.applyHotpatch(() => {});
  assert.equal(res.status, 'up-to-date');
  assert.equal(res.current, '1.1.352');
});

test('hotpatchDiagnostics 返回关键路径字段', () => {
  const hp = loadHotpatch({ fs: { existsSync: () => false, readFileSync: () => '1.1.352' } });
  const d = hp.hotpatchDiagnostics();
  assert.equal(d.version, '1.1.352');
  assert.equal(d.pyrtExists, false);
  assert.ok(d.dir && d.modules && d.pyrt && d.localSource);
});

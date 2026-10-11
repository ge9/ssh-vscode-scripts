// 使い方 (Code.exe を ELECTRON_RUN_AS_NODE=1 で起動して実行する):
//   vscode-helper.js [--app <resources/app>] sign <commit>           標準入力のデータを vsda で署名して標準出力へ
//   vscode-helper.js [--app <resources/app>] vsce <commit> <引数...>   該当コミットの vsce-sign をそのまま実行 (終了コードも引き継ぐ)
const { spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');

const VSCE_SIGN = process.platform === 'win32' ? 'vsce-sign.exe' : 'vsce-sign';

function fail(msg, code = 1) {
  process.stderr.write(msg + '\n', () => process.exit(code));
}

function appDirs(appDir, commit) {
  const exeDir = path.dirname(process.execPath);
  return [
    appDir,
    path.join(exeDir, commit.slice(0, 10), 'resources', 'app'),
    path.join(exeDir, 'resources', 'app'),
    path.join(exeDir, '..', 'Resources', 'app'),
  ].filter(Boolean).filter(app => {
    try {
      return JSON.parse(fs.readFileSync(path.join(app, 'product.json'), 'utf8')).commit === commit;
    } catch {
      return false;
    }
  });
}

function findInApp(appDir, commit, ...rel) {
  for (const app of appDirs(appDir, commit)) {
    for (const nm of ['node_modules', 'node_modules.asar.unpacked']) {
      const p = path.join(app, nm, ...rel);
      if (fs.existsSync(p)) return p;
    }
  }
  return null;
}

function sign(appDir, commit) {
  const dir = findInApp(appDir, commit, 'vsda');
  if (!dir) return fail('vsda not found for ' + commit + ' (execPath=' + process.execPath + ')');

  let data = '';
  process.stdin.setEncoding('utf8');
  process.stdin.on('data', d => (data += d));
  process.stdin.on('end', () => {
    try {
      const { signer } = require(dir);
      process.stdout.write(new signer().sign(data));
    } catch (e) {
      fail('sign failed: ' + e.message);
    }
  });
}

function vsce(appDir, commit, args) {
  const exe = findInApp(appDir, commit, '@vscode', 'vsce-sign', 'bin', VSCE_SIGN);
  if (!exe) return fail('vsce-sign not found for ' + commit + ' (execPath=' + process.execPath + ')');

  const r = spawnSync(exe, args, { cwd: path.dirname(exe), stdio: 'inherit', windowsHide: true });
  if (r.error) return fail('vsce-sign failed to start: ' + r.error.message, 255);
  process.exit(r.status === null ? 255 : r.status);
}

function main() {
  let argv = process.argv.slice(2);
  let appDir;
  if (argv[0] === '--app') {
    appDir = argv[1];
    argv = argv.slice(2);
  }
  const [mode, commit, ...rest] = argv;
  if (!['sign', 'vsce'].includes(mode) || !/^[0-9a-f]{40}$/.test(commit || '')) {
    return fail('usage: vscode-helper.js [--app <resources/app>] sign <commit> | vsce <commit> <args...>');
  }
  if (mode === 'sign') sign(appDir, commit);
  else vsce(appDir, commit, rest);
}

main();
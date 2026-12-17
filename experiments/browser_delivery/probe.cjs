// Use only a freshly launched test runtime and the bundled synthetic page.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {pathToFileURL} = require('node:url');

const fixture = path.join(__dirname, 'fixture.html');
const mixed = '鲸🐋xyz';
const long = '鲸尾中文🐋'.repeat(500);
const cases = [
  // id, action, payload, expected text, expected text after one undo (if tested)
  ['normal', 'select', mixed, '首' + mixed + '尾', '首old尾'],
  ['long', 'insert', long, long, ''],
  ['rich', 'insert', mixed, mixed, ''],
  ['short', 'insert', mixed, '鲸🐋xy', ''],
  ['password', 'block', mixed, ''],
  ['normal', 'moveBefore', mixed, ''],
  ['normal', 'moveCaret', mixed, '首old尾'],
  ['normal', 'cancel', mixed, ''],
  ['normal', 'clear', mixed, ''],
  ['normal', 'moveAfter', mixed, mixed],
  ['normal', 'replace', mixed, mixed],
];

async function probe(load, evaluate, insert) {
  const result = [];
  for (const [id, action, sample, expected, undo] of cases) {
    await load();
    const key = id + '.' + action;
    const allowed = await evaluate(`setup('${id}', '${action}')`);
    assert.equal(allowed, !['block', 'moveBefore', 'moveCaret'].includes(action), key);
    if (allowed) await insert(sample);
    const state = await evaluate(`read('${id}')`);
    assert.equal(state.value, expected, key);
    assert.equal(state.other, '', key);
    assert.equal(state.replaced, action === 'replace', key);
    if (action === 'moveAfter') assert.equal(state.focus, 'other', key);
    const types = allowed ? (action === 'cancel' ? ['beforeinput'] : ['beforeinput', 'input']) : [];
    assert.deepEqual(state.events, types.map(type => [type, id, 'insertText', true]), key);
    if (undo !== undefined) {
      assert.equal(await evaluate("document.execCommand('undo')"), true, key);
      assert.equal((await evaluate(`read('${id}')`)).value, undo, key);
    }
    result.push({key, allowed, units: state.value.length, events: types, undo: undo !== undefined});
  }

  // A focus switch between guard and send can redirect even one whole insertion.
  await load();
  assert.equal(await evaluate("setup('normal', 'insert')"), true);
  await evaluate("field('other').focus()");
  await insert(mixed);
  const redirected = await evaluate("read('normal')");
  assert.equal(redirected.value, '');
  assert.equal(redirected.other, mixed);
  result.push({key: 'lateFocusChange', redirectedUnits: redirected.other.length});

  // Page-only comparison. These are editing commands, not Windows keystrokes.
  for (const action of ['moveAfter', 'replace']) {
    for (const split of [true, false]) {
      await load();
      assert.equal(await evaluate(`setup('normal', '${action}')`), true);
      const sample = '甲乙丙';
      for (const part of split ? [...sample] : [sample]) {
        await evaluate(`document.execCommand('insertText', false, '${part}')`);
      }
      const state = await evaluate("read('normal')");
      assert.equal(state.value, split ? '甲' : sample);
      assert.equal(state.other, split && action === 'moveAfter' ? '乙丙' : '');
      assert.equal(state.replaced, action === 'replace');
      result.push({key: 'dom.' + action, split, units: state.value.length, other: state.other.length});
    }
  }
  return result;
}

async function chromiumRun() {
  const {chromium} = require(process.env.TEST_PLAYWRIGHT || 'playwright-core');
  const browser = await chromium.launch({
    headless: true, chromiumSandbox: true, executablePath: process.env.TEST_CHROME,
    args: ['--disable-background-networking', '--disable-sync'],
  });
  try {
    const page = await browser.newPage({offline: true, serviceWorkers: 'block'});
    const result = await probe(() => page.goto(pathToFileURL(fixture).href),
      script => page.evaluate(script), text => page.keyboard.insertText(text));
    return {chromium: browser.version(), result};
  } finally {
    await browser.close();
  }
}

async function electronRun(app, BrowserWindow) {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'delivery-electron-'));
  app.setPath('userData', profile);
  app.setPath('sessionData', profile);
  app.disableHardwareAcceleration();
  app.commandLine.appendSwitch('disable-background-networking');
  await app.whenReady();
  const win = new BrowserWindow({
    show: false,
    webPreferences: {sandbox: true, contextIsolation: true, nodeIntegration: false, backgroundThrottling: false},
  });
  const contents = win.webContents;
  contents.session.webRequest.onBeforeRequest((details, callback) => {
    callback({cancel: details.url !== pathToFileURL(fixture).href});
  });
  const result = await probe(() => win.loadFile(fixture),
    script => contents.executeJavaScript(script), text => contents.insertText(text));
  return {electron: process.versions.electron, chromium: process.versions.chrome, result};
}

async function main() {
  const host = process.versions.electron && require('electron');
  try {
    const report = host ? await electronRun(host.app, host.BrowserWindow) : await chromiumRun();
    const output = JSON.stringify(report, null, 2);
    if (process.env.DELIVERY_REPORT) fs.writeFileSync(process.env.DELIVERY_REPORT, output, {flag: 'wx'});
    else console.log(output);
  } catch (error) {
    console.error(error);
    process.exitCode = 1;
  } finally {
    if (host) host.app.exit(process.exitCode || 0);
  }
}
main();

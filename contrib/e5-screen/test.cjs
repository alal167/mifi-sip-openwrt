const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync('sip-gateway/index.html', 'utf8');
const elements = Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(([, id]) =>
    [id, {removeAttribute(name) { delete this[name]; }}]));
const calls = [];
const state = {running: true, idle: true, restart: true, available: [true, true], online: [true, false]};
let back, tick, now = 0;
const context = {
    Date: {now: () => now},
    document: {getElementById: id => elements[id], addEventListener() {}},
    setInterval(fn, delay) { if (delay === 1000) tick = fn; },
    e5: {
        onBack(fn) { back = fn; },
        async api(path, options) {
            if (path === '/status') return state;
            calls.push([path, options.body]);
            return path === '/pair' ? {png: 'data:image/png;base64,AA=='} : {ok: true};
        }
    }
};
vm.runInNewContext(fs.readFileSync('sip-gateway/screen.js', 'utf8'), context);
const flush = () => new Promise(resolve => setImmediate(resolve));
async function check() {
    await flush();
    assert.equal(elements.dual.disabled, false);
    elements.dual.onclick();
    assert.equal(calls.length, 0);
    await elements.yes.onclick();
    assert.equal(calls[0][1].mode, 'dual');
    assert.ok(elements.qr.src);
    back();
    await flush();
    assert.equal(elements.qr.src, undefined);
    assert.equal(calls[1][0], '/revoke');
    elements.zero.onclick();
    await elements.yes.onclick();
    now = 300001;
    tick();
    assert.equal(elements.qr.src, undefined);
    elements.one.onclick();
    const pending = elements.yes.onclick();
    back();
    await pending;
    assert.equal(calls.at(-1)[0], '/revoke');
    assert.equal(elements.qr.src, undefined);
    elements.restart.onclick();
    elements.cancel.onclick();
    assert.equal(calls.at(-1)[0], '/revoke');
    elements.restart.onclick();
    await Promise.all([elements.yes.onclick(), elements.yes.onclick()]);
    assert.equal(calls.filter(([path]) => path === '/restart').length, 1);
    assert.equal(calls.at(-1)[1].confirm, true);
}
check().catch(error => { console.error(error); process.exitCode = 1; });

'use strict';
import { readfile } from 'fs';

let source = readfile('sip-gateway/backend.uc');
let state = { running: true, enabled: true, voice_ready: true, bridge: null,
    calls: [], internal_calls: [], registrations: [{ username: 'first' }] };
let accounts = [{ username: 'first', sim: 0, enabled: true },
                { username: 'second', sim: 1, enabled: true }];
let saved = {};
let writes = [];
let interrupt = false;
let ctx = {
    state_get: function(key) { return saved[key]; },
    state_put: function(key, value) {
        saved[key] = value;
        if (interrupt) state.calls = [{ state: 'ringing-in' }];
    },
    ubus: function(object, method, args) {
        assert(object == 'e5-sip');
        if (method == 'status') return state;
        if (method == 'config') return { accounts };
        push(writes, { method, args });
        if (method == 'provision') return { png: 'data:image/png;base64,AA==', url: 'fixture' };
        return { ok: true };
    }
};
let defaults = loadstring(source)()(ctx);
let confirm = { body: { confirm: true } };
let dual = { body: { mode: 'dual' } };
assert(defaults['POST /pair'](dual).error);
assert(!defaults['POST /restart'](confirm).ok && !length(writes));
source = replace(source, "let origin = '';", "let origin = 'https://example.invalid';");
source = replace(source, "let users = ['', ''];", "let users = ['first', 'second'];");
source = replace(source, 'let allowRestart = false;', 'let allowRestart = true;');
let api = loadstring(source)()(ctx);
let status = api['GET /status']();
assert(status.idle && status.online[0] && !status.online[1]);
assert(api['POST /pair']({ body: { mode: 'other' } }).error);
accounts[1].enabled = false;
assert(api['POST /pair'](dual).error && !length(writes));
accounts[1].enabled = true;
let result = api['POST /pair'](dual);
assert(result.png && !result.url);
assert(writes[0].args.username == 'first' && writes[0].args.companion == 'second');
assert(api['POST /revoke'](dual).ok && writes[1].args.username == 'first');
assert(api['POST /pair']({ body: { mode: '1' } }).png && writes[2].args.username == 'second');
assert(!api['POST /restart']({ body: {} }).ok);
for (let key, value in { calls: [{}], internal_calls: [{}], bridge: {}, voice_ready: false, running: false }) {
    let original = state[key];
    state[key] = value;
    assert(!api['POST /restart'](confirm).ok);
    state[key] = original;
}
interrupt = true;
assert(!api['POST /restart'](confirm).ok && length(writes) == 3);
interrupt = false;
state.calls = [];
saved = {};
assert(api['POST /restart'](confirm).ok && writes[3].method == 'service');
assert(!api['POST /restart'](confirm).ok && length(writes) == 4);
print('E5 screen backend fixtures passed\n');
let request = { body: { target: 'portable', confirm: true } };
assert(api['POST /network'](request).error);
source = replace(source, 'let allowNetwork = false;', 'let allowNetwork = true;');
saved = {};
let mode = { switching: false, home: true };
ctx.sh_json = function(command) {
    if (index(command, ' portable') >= 0) return { ok: true };
    return mode;
};
api = loadstring(source)()(ctx);
assert(api['GET /status']().network == 'home');
assert(api['POST /pair'](dual).error);
assert(api['POST /network'](request).ok);
mode.switching = true;
assert(!api['GET /status']().idle && api['POST /network'](request).error);
mode = { switching: false, home: false };
assert(api['POST /network'](request).error);
request.body.target = 'home';
assert(api['POST /network'](request).error == 'invalid_wifi');
state.calls = [{}];
assert(api['POST /network'](request).error == 'not_ready');

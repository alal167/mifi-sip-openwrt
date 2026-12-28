'use strict';

let origin = '';
let users = ['', ''];
let allowRestart = false;

return function(ctx) {
    function status() {
        let state = ctx.ubus('e5-sip', 'status', {});
        if (type(state) != 'object') return { error: 'unavailable' };
        let running = state.running === true && state.enabled === true;
        let idle = running && state.voice_ready === true && exists(state, 'bridge') && state.bridge === null &&
            type(state.calls) == 'array' && !length(state.calls) &&
            type(state.internal_calls) == 'array' && !length(state.internal_calls);
        let online = [false, false];
        for (let item in (state.registrations ?? [])) {
            for (let slot = 0; slot < 2; slot++)
                if (users[slot] && item.username === users[slot]) online[slot] = true;
        }
        let available = [false, false];
        if (running && origin) {
            let config = ctx.ubus('e5-sip', 'config', {});
            for (let account in (config?.accounts ?? [])) {
                let slot = account.sim;
                if ((slot === 0 || slot === 1) && users[slot] &&
                    users[slot] === account.username && account.enabled === true)
                    available[slot] = true;
            }
        }
        let cooldown = max(0, (ctx.state_get('restart')?.until ?? 0) - time());
        return { running, idle, online, available, cooldown, audio: state.audio_ready === true,
            restart: allowRestart && idle && !cooldown };
    }

    return {
        'GET /status': status,
        'POST /pair': function(req) {
            let mode = req.body?.mode;
            if (mode !== '0' && mode !== '1' && mode !== 'dual') return { error: 'mode' };
            let current = status();
            let slot = mode == '1' ? 1 : 0;
            if (!current.idle || !current.available[slot] || (mode == 'dual' && !current.available[1]))
                return { error: 'unavailable' };
            let code = ctx.ubus('e5-sip', 'provision', {
                username: users[slot], companion: mode == 'dual' ? users[1] : '', origin
            });
            if (type(code?.png) != 'string' || index(code.png, 'data:image/png;base64,') != 0)
                return { error: 'unavailable' };
            return { png: code.png };
        },
        'POST /revoke': function(req) {
            let mode = req.body?.mode;
            if (mode !== '0' && mode !== '1' && mode !== 'dual') return { ok: false };
            let username = users[mode == '1' ? 1 : 0];
            if (!origin || !username) return { ok: false };
            let result = ctx.ubus('e5-sip', 'revoke', { username });
            return { ok: result?.ok === true };
        },
        'POST /restart': function(req) {
            if (req.body?.confirm !== true || !allowRestart || !status().restart)
                return { ok: false };
            ctx.state_put('restart', { until: time() + 30 });
            if (!status().idle) return { ok: false };
            let result = ctx.ubus('e5-sip', 'service', { action: 'restart' });
            return { ok: result?.ok === true };
        }
    };
};

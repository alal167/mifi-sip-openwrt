'use strict';
const el = id => document.getElementById(id);
const labels = {'0': 'Slot 0', '1': 'Slot 1', dual: '双槽（默认 Slot 0）'};
let action = null;
let deadline = 0;
let busy = false;
let reading = false;
let dismissed = false;

function show(page) {
    for (const name of ['home', 'confirm', 'pair']) el(name).hidden = name !== page;
}

function render(state) {
    const ready = state?.running && state.idle;
    el('state').textContent = !state || state.error ? '状态未知' : !state.running ? '未运行' :
        state.idle ? '运行中' : '通话中或未就绪';
    const slots = [0, 1].map(slot => `Slot ${slot} ${state?.online?.[slot] ? '已注册' : '未注册'}`);
    el('details').textContent = state?.running ? slots.join(' · ') +
        (state.audio ? ' · 音频就绪' : ' · 音频未就绪') : '请检查网关服务';
    el('zero').disabled = !(ready && state.available[0]);
    el('one').disabled = !(ready && state.available[1]);
    el('dual').disabled = el('zero').disabled || el('one').disabled;
    el('restart').disabled = !(ready && state.restart);
    el('restart').textContent = state?.cooldown ? `重启冷却 ${state.cooldown}s` : '重启网关';
}

async function refresh() {
    if (reading || busy || action || document.hidden) return;
    reading = true;
    try { render(await e5.api('/status')); }
    catch { render(null); }
    finally { reading = false; }
}

function home(message) {
    el('qr').removeAttribute('src');
    deadline = 0;
    action = null;
    busy = false;
    show('home');
    render(null);
    el('note').textContent = message;
    refresh();
}

function ask(mode) {
    if (busy || action) return;
    action = mode;
    const restart = mode === 'restart';
    el('question').textContent = restart ? '重启 SIP 网关？' : `绑定 ${labels[mode]}？`;
    el('warning').textContent = restart ? '注册将短暂断开，请勿在此期间发起通话。' :
        '扫码可获取账号配置并更改默认账号。仅向可信手机展示，旧码可能失效。';
    show('confirm');
}

async function revoke() {
    if (!deadline) return;
    busy = true;
    deadline = 0;
    el('qr').removeAttribute('src');
    try {
        const result = await e5.api('/revoke', {body: {mode: action}});
        if (!result.ok) throw new Error();
        home('已撤码，已导入的账号仍有效');
    } catch { home('撤码未确认，请在 LuCI 撤销或等待过期'); }
}

function tick() {
    if (!deadline) return;
    const left = Math.ceil((deadline - Date.now()) / 1000);
    if (left <= 0) return home('显示已超时，请重新生成');
    el('time').textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`;
}

async function submit() {
    if (busy || !action) return;
    busy = true;
    dismissed = false;
    const started = Date.now();
    try {
        if (action === 'restart') {
            const result = await e5.api('/restart', {body: {confirm: true}});
            return home(result.ok ? '已请求重启，请等待重新注册' : '未确认重启，请检查通话状态');
        }
        const result = await e5.api('/pair', {body: {mode: action}});
        if (!result.png) return home('无法生成，请检查账号和网关状态');
        deadline = started + 300000;
        if (dismissed || document.hidden) return revoke();
        el('qr').src = result.png;
        show('pair');
        busy = false;
        tick();
    } catch { home('请求未确认，请在 LuCI 检查'); }
}

function back() {
    if (!action) return false;
    dismissed = true;
    if (deadline) revoke();
    else if (!busy) home('');
    return true;
}

el('zero').onclick = () => ask('0');
el('one').onclick = () => ask('1');
el('dual').onclick = () => ask('dual');
el('restart').onclick = () => ask('restart');
el('yes').onclick = submit;
el('cancel').onclick = back;
el('done').onclick = revoke;
e5.onBack(back);
document.addEventListener('visibilitychange', () => document.hidden ? back() : refresh());
setInterval(tick, 1000);
setInterval(refresh, 5000);
refresh();

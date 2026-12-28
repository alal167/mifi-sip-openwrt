'use strict';
const el = id => document.getElementById(id);
const labels = {'0': 'Slot 0', '1': 'Slot 1', dual: '双槽（默认 Slot 0）'};
let action = null;
let deadline = 0;
let busy = false;
let reading = false;
let dismissed = false;

function show(page) {
    for (const name of ['home', 'confirm', 'pair', 'network-page', 'wifi-page']) el(name).hidden = name !== page;
}

function render(state) {
    const ready = state?.running && state.idle;
    const info = state?.info;
    const homeMode = info?.network === 'home';
    const mode = homeMode ? '居家' : info?.network === 'portable' ? '随身' : info?.switching ? '切换中' : '未确认';
    el('network').hidden = !info;
    el('network').textContent = `网络模式 · ${mode}`;
    el('network-state').textContent = mode;
    el('network-target').textContent = info?.listen || '';
    el('network-note').textContent = info?.switching ? '正在切换，请勿关机' : feedback || info?.message || '';
    el('switch').hidden = !homeMode;
    el('switch').disabled = !ready || !!state?.cooldown;
    for (const name of ['choose', 'manual']) {
        el(name).hidden = homeMode;
        el(name).disabled = !ready || info?.network !== 'portable' || !!state?.cooldown;
    }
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
    if (reading || busy || (action && action !== 'network') || document.hidden) return;
    reading = true;
    try {
        const state = await e5.api('/status');
        if (!busy) render(state);
    }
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

let selected = null, typed = '', caps = false, symbols = false, revealed = false;
let feedback = '', restoring = false;
function lock(value) {
    busy = value;
    for (const name of ['manual', 'choose', 'switch', 'network-back']) el(name).disabled = value;
}
function resetList() {
    feedback = '';
    restoring = false;
    el('switch').textContent = '恢复热点';
    el('networks').replaceChildren();
}
el('network').onclick = () => {
    action = 'network';
    resetList();
    show('network-page');
    refresh();
};
el('network-back').onclick = () => {
    resetList();
    home('');
};
function renderInput() {
    const naming = selected === null;
    el('wifi-title').textContent = naming ? '网络名称' : 'Wi-Fi 密码';
    el('wifi-name').textContent = naming ? '输入 Wi-Fi 名称' : selected;
    el('count').textContent = typed.length + (naming ? ' / 32' : ' / 63 · 至少 8 位');
    el('typed').textContent = naming || revealed ? typed : '•'.repeat(typed.length);
    el('typed').scrollLeft = el('typed').scrollWidth;
    el('show').hidden = naming;
    el('show').textContent = revealed ? '隐藏' : '显示';
    el('join').textContent = naming ? '下一步' : '确认连接';
    el('join').disabled = typed.length < (selected === null ? 1 : 8);
}
function appendKey(key) {
    if (typed.length < (selected === null ? 32 : 63)) typed += key;
    renderInput();
}
function keyboard() {
    const letters = '1234567890qwertyuiopasdfghjkl-zxcvbnm_@.';
    const chars = symbols ? '!@#$%^&*()_+-=[]{}|;:\'",.<>/?`~\\' : caps ? letters.toUpperCase() : letters;
    el('keys').replaceChildren();
    el('shift').textContent = caps ? '小写' : '大写';
    el('symbols').textContent = symbols ? '字母' : '符号';
    for (const key of chars) {
        const button = document.createElement('button');
        button.textContent = key;
        button.onclick = () => appendKey(key);
        el('keys').appendChild(button);
    }
}
function enterWifi(ssid) {
    selected = ssid;
    typed = '';
    caps = symbols = revealed = restoring = false;
    el('switch').textContent = '恢复热点';
    el('network-page').hidden = true;
    el('wifi-page').hidden = false;
    keyboard();
    renderInput();
}
function closeWifi() {
    selected = null;
    typed = '';
    revealed = false;
    el('typed').textContent = '';
    el('wifi-name').textContent = '';
    el('wifi-page').hidden = true;
    el('network-page').hidden = false;
}
el('shift').onclick = () => { caps = !caps; symbols = false; keyboard(); };
el('symbols').onclick = () => { symbols = !symbols; keyboard(); };
el('show').onclick = () => { revealed = !revealed; renderInput(); };
el('erase').onclick = () => { typed = typed.slice(0,-1); renderInput(); };
el('blank').onclick = () => appendKey(' ');
el('wifi-back').onclick = closeWifi;
el('manual').onclick = () => enterWifi(null);
el('choose').onclick = async () => {
    resetList();
    lock(true);
    el('network-note').textContent = '正在扫描附近网络…';
    try {
        const data = await e5.api('/scan', {body:{}});
        const names = new Set();
        for (const row of data.rows.sort((first,second) => second.signal - first.signal)) {
            if (!row.supported || names.has(row.ssid)) continue;
            names.add(row.ssid);
            const button = document.createElement('button');
            button.textContent = row.ssid + ' · ' + row.signal + ' dBm';
            button.onclick = () => enterWifi(row.ssid);
            el('networks').appendChild(button);
        }
        feedback = names.size ? '选择 Wi-Fi 后输入密码' : '未发现兼容网络，可手动输入';
    } catch { feedback = '扫描失败，可手动输入'; }
    finally { lock(false); el('network-note').textContent = feedback; }
};
async function changeNetwork(body) {
    resetList();
    lock(true);
    el('network-note').textContent = '检查通话状态…';
    try {
        const result = await e5.api('/network', {body:{confirm:true,...body}});
        if (!result.ok) throw new Error();
        el('network-note').textContent = '正在切换，请勿关机';
    } catch { feedback = '切换未确认，请核对网络和通话状态'; el('network-note').textContent = feedback; }
    finally { lock(false); refresh(); }
}
el('switch').onclick = () => {
    if (el('switch').disabled) return;
    if (restoring) return changeNetwork({target:'portable'});
    restoring = true;
    el('switch').textContent = '确认恢复热点';
};
el('join').onclick = () => {
    if (el('join').disabled) return;
    if (selected === null) return enterWifi(typed);
    const body = {target:'home', ssid:selected, password:typed};
    closeWifi();
    return changeNetwork(body);
};
function back() {
    if (!action) return false;
    if (action === 'network') {
        if (!el('wifi-page').hidden) closeWifi();
        else if (!busy) el('network-back').onclick();
        return true;
    }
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

/**
 * Load the built admin.bundle.js in a permissive browser stub (#1344).
 *
 * The host page is one plain script, so a panel that references something
 * defined later (or only in admin.js) fails nowhere but in the browser. This
 * evaluates the bundle top to bottom in a fresh vm context, in file order, and
 * prints a JSON report instead of throwing:
 *   error       null, or {name, message} of the first exception
 *   namespaces  which window.QuizifyAdmin* namespaces exist afterwards
 *   api         for each of them, its keys and what typeof each is
 *   modules     which panel modules, evaluated ALONE in an empty context,
 *               loaded without error (a panel must not need the core at load)
 *
 * The stub is deliberately forgiving (every element answers every call), so
 * the only thing it can catch is what it is for: ReferenceError and friends at
 * load. Behaviour is tested elsewhere.
 */
'use strict';

const fs = require('fs');
const vm = require('vm');

const [bundlePath, ...modulePaths] = process.argv.slice(2);

function anything() {
    const fn = function () { return anything(); };
    return new Proxy(fn, {
        get(_t, prop) {
            if (prop === Symbol.toPrimitive) return () => '';
            if (prop === 'then') return undefined;           // not a thenable
            if (prop === 'length') return 0;
            if (prop === 'forEach' || prop === 'map' || prop === 'filter' || prop === 'some') {
                return function () { return []; };
            }
            if (prop === 'classList') return { add() {}, remove() {}, toggle() {}, contains() { return false; } };
            if (prop === 'style' || prop === 'dataset') return {};
            if (prop === 'options') return { length: 0 };
            return anything();
        },
        set() { return true; },
        apply() { return anything(); },
    });
}

function makeContext() {
    const listeners = {};
    const doc = {
        getElementById: () => anything(),
        querySelector: () => null,
        querySelectorAll: () => [],
        createElement: () => anything(),
        addEventListener() {},
        removeEventListener() {},
        readyState: 'complete',
        visibilityState: 'visible',
        body: anything(),
        documentElement: anything(),
        head: anything(),
        title: '',
    };
    const store = () => ({ getItem: () => null, setItem() {}, removeItem() {} });
    const win = {
        document: doc,
        localStorage: store(),
        sessionStorage: store(),
        location: { origin: 'http://x', host: 'x', href: 'http://x/', protocol: 'http:', search: '', pathname: '/quizify/admin' },
        navigator: { userAgent: 'node', maxTouchPoints: 0 },
        matchMedia: () => ({ matches: false, addEventListener() {} }),
        addEventListener() {},
        removeEventListener() {},
        fetch: () => Promise.reject(new Error('offline')),
        WebSocket: function () { return anything(); },
        setTimeout: () => 0,
        clearTimeout() {},
        setInterval: () => 0,
        clearInterval() {},
        requestAnimationFrame: () => 0,
        console: { log() {}, warn() {}, error() {}, info() {}, debug() {} },
        t: (k) => k,
        // What the pages load ahead of admin.js (i18n.js, utils.js, common.bundle.js).
        QuizifyI18n: undefined,
        QuizifyUtils: { escapeHtml: (s) => String(s), readAdminToken: () => null },
        QuizifyClientCore: anything(),
        QuizifyRenderShared: anything(),
        QuizifyTokens: {},
        quizifyIsIdleForReload: () => true,
    };
    win.window = win;
    win.self = win;
    win.globalThis = win;
    return vm.createContext(win);
}

function run(path, ctx) {
    try {
        vm.runInContext(fs.readFileSync(path, 'utf8'), ctx, { filename: path, timeout: 5000 });
        return null;
    } catch (e) {
        return { name: e && e.name, message: String(e && e.message) };
    }
}

const report = { error: null, namespaces: [], api: {}, modules: {} };

// Scripts admin.html loads ahead of the bundle and the bundle really reads at
// load: icons.js (QuizifyIcons) and utils.js (QuizifyUtils), the real ones.
const path = require('path');
// The page loads these two before the bundle, and a panel may read them while
// it loads, so they are part of "its own context" too.
function preload(c) {
    for (const pre of ['icons.js', 'utils.js']) {
        const err = run(path.join(path.dirname(bundlePath), pre), c);
        if (err) report.preload = Object.assign({ file: pre }, err);
    }
}
const ctx = makeContext();
preload(ctx);
const castDismiss = {};
const castModal = {classList: {
    add(name) { if (name === 'hidden') report.castClosed = true; },
    remove(name) { if (name === 'hidden') report.castOpened = true; }
}};
const tvButton = {
    addEventListener(name, fn) { if (name === 'click') this.click = fn; },
    focus() { report.castFocusRestored = true; },
    classList: {toggle() {}}
};
const cancel = {addEventListener(name, fn) { castDismiss[name] = fn; }};
ctx.document.getElementById = id => {
    if (id === 'admin-tv-btn') return tvButton;
    if (id === 'native-cast') return null;
    if (id === 'cast-tv-cancel-btn') return cancel;
    if (id === 'cast-tv-modal') return castModal;
    return anything();
};
report.error = run(bundlePath, ctx);
if (tvButton.click) tvButton.click();
if (castDismiss.click) castDismiss.click();
report.namespaces = Object.keys(ctx).filter((k) => /^QuizifyAdmin/.test(k)).sort();
for (const ns of report.namespaces) {
    report.api[ns] = {};
    for (const k of Object.keys(ctx[ns] || {})) {
        // Read through the descriptor: an accessor must not be invoked here.
        const d = Object.getOwnPropertyDescriptor(ctx[ns], k);
        report.api[ns][k] = d && d.get ? 'accessor' : typeof ctx[ns][k];
    }
}

for (const m of modulePaths) {
    const solo = makeContext();
    preload(solo);
    report.modules[m] = run(m, solo);
}
process.stdout.write(JSON.stringify(report));

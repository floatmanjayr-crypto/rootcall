const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || '@playwright/test');
const baseURL = process.env.ROOTCALL_PREVIEW_URL || 'http://127.0.0.1:8765';

const CONFIG = { line_configured: true, client_cell: '+12025550199', trusted_contacts: [], trusted_routing_enabled: true,
    voice_id: '', call_handling_mode: 'screen_and_notify', transfer_number: '', live_transfer_available: false,
    email_alerts_enabled: true, sms_hide_details: true };

const PHONE_UA = 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36';

async function open(browser, { enabled, support, permission, width, userAgent = PHONE_UA }) {
    const page = await (await browser.newContext({ viewport: { width, height: 900 }, userAgent })).newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.route('https://fonts.googleapis.com/**', r => r.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('https://fonts.gstatic.com/**', r => r.abort());
    await page.route('https://cdnjs.cloudflare.com/**', r => r.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('https://esm.sh/**', r => r.fulfill({ contentType: 'application/javascript', body: 'export class RetellClient {}' }));
    await page.addInitScript(({ support, permission }) => {
        localStorage.setItem('access_token', 'tok');
        window.__calls = [];
        if (!support) {
            delete window.PushManager;
        } else {
            let subscription = null;
            const fakeSub = { endpoint: 'https://fcm.googleapis.com/fcm/send/xyz', toJSON() { return { endpoint: this.endpoint, keys: { p256dh: 'p256dh-key-value', auth: 'authsecret' } }; }, async unsubscribe() { subscription = null; window.__calls.push('unsubscribe'); return true; } };
            const registration = { pushManager: { async getSubscription() { return subscription; }, async subscribe(opts) { window.__calls.push('subscribe:' + opts.userVisibleOnly + ':' + opts.applicationServerKey.length); subscription = fakeSub; return fakeSub; } } };
            Object.defineProperty(navigator, 'serviceWorker', { configurable: true, value: {
                register: async () => registration, ready: Promise.resolve(registration), getRegistration: async () => registration } });
            window.PushManager = function () {};
            window.Notification = { permission, requestPermission: async () => { window.Notification.permission = 'granted'; return 'granted'; } };
        }
    }, { support, permission });
    const state = { subscribed: [], tests: 0, unsubscribed: [] };
    await page.route('**/api/**', route => {
        const request = route.request();
        const path = new URL(request.url()).pathname;
        const json = (data, status = 200) => route.fulfill({ status, json: data });
        if (path === '/api/push/config') return json({ enabled, public_key: 'BOKeF1An2l0RGs8lvJNO-JMTPdAIss9_i7BooKt1R0YDb2YsH_J_xPao6BVNtLXvXBwDOEdlJ8sL8Nsl1AbCDb4', devices: 0 });
        if (path === '/api/push/subscribe') { state.subscribed.push(request.postDataJSON()); return json({ success: true }); }
        if (path === '/api/push/test') { state.tests++; return json({ sent: 1 }); }
        if (path === '/api/push/unsubscribe') { state.unsubscribed.push(request.postDataJSON()); return json({ success: true }); }
        const map = {
            '/api/auth/me': { id: 1, email: 'o@example.com', full_name: 'Jordan Green', next_url: '/static/client-portal.html' },
            '/api/rootcall/voice-options': { voices: [] }, '/api/rootcall/my-number': { has_number: true, number: '+12025550100' },
            '/api/rootcall/stats/1': { spam_blocked: 0, calls_screened: 0, trusted_calls: 0, total_calls: 0 },
            '/api/rootcall/config/1': CONFIG, '/api/rootcall/calls/1': [], '/api/rootcall/live-calls': [],
            '/api/payments/status': { managed: true, status: 'active', needs_attention: false, cancel_at_period_end: false, service_policy: 'warnings_only' },
        };
        return path in map ? json(map[path]) : json({}, 500);
    });
    await page.goto(`${baseURL}/static/client-portal.html`);
    await page.waitForFunction(() => typeof dashboardLoading !== 'undefined' && !dashboardLoading && CLIENT_ID === 1);
    await page.evaluate(() => showPage('settings'));
    return { page, errors, state };
}

(async () => {
    const browser = await chromium.launch({ headless: true });
    try {
        for (const width of [1200, 390]) {
            // full flow: off -> on -> test -> off
            let { page, errors, state } = await open(browser, { enabled: true, support: true, permission: 'default', width });
            await page.getByText('Notifications are off for this device.').waitFor();
            await page.getByRole('button', { name: 'Turn on notifications' }).click();
            await page.getByText('Notifications are on for this device.').waitFor();
            assert.equal(state.subscribed.length, 1);
            assert.equal(state.subscribed[0].endpoint, 'https://fcm.googleapis.com/fcm/send/xyz');
            assert.equal(state.subscribed[0].keys.auth, 'authsecret');
            assert.match(await page.evaluate(() => window.__calls[0]), /^subscribe:true:65$/);
            await page.getByRole('button', { name: 'Send a test' }).click();
            await page.getByText(/Test sent/).waitFor();
            assert.equal(state.tests, 1);
            await page.getByRole('button', { name: 'Turn off on this device' }).click();
            await page.getByText('Notifications are off for this device.').waitFor();
            assert.equal(state.unsubscribed.length, 1);
            assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, 'no horizontal overflow');
            assert.deepEqual(errors, []);
            await page.close();

            // desktop: no buttons, points to the phone
            ({ page, errors } = await open(browser, { enabled: true, support: true, permission: 'default', width,
                userAgent: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36' }));
            await page.locator('#push-status').filter({ hasText: /sent to your phone/ }).waitFor();
            for (const id of ['push-on', 'push-test', 'push-off']) assert.equal(await page.locator('#' + id).isVisible(), false);
            assert.deepEqual(errors, []);
            await page.close();

            // server without keys
            ({ page, errors } = await open(browser, { enabled: false, support: true, permission: 'default', width }));
            await page.getByText(/not available yet/).waitFor();
            assert.equal(await page.locator('#push-on').isVisible(), false);
            await page.close();

            // blocked permission
            ({ page } = await open(browser, { enabled: true, support: true, permission: 'denied', width }));
            await page.getByText(/blocked for this site/).waitFor();
            await page.close();

            // unsupported browser (iPhone before installing)
            ({ page, errors } = await open(browser, { enabled: true, support: false, permission: 'default', width }));
            await page.locator('#push-status').filter({ hasText: /does not support notifications/ }).waitFor();
            assert.deepEqual(errors, []);
            await page.close();
        }
        console.log('PASS phone notification card');
    } finally {
        await browser.close();
    }
})();

const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || '@playwright/test');
const baseURL = process.env.ROOTCALL_PREVIEW_URL || 'http://127.0.0.1:8765';

(async () => {
    const browser = await chromium.launch({ headless: true });
    try {
        for (const [width, available] of [[1200, false], [390, true]]) {
            const page = await browser.newPage({ viewport: { width, height: 900 } });
            const errors = [];
            page.on('pageerror', e => errors.push(e.message));
            await page.route('https://fonts.googleapis.com/**', r => r.fulfill({ contentType: 'text/css', body: '' }));
            await page.route('https://fonts.gstatic.com/**', r => r.abort());
            await page.route('https://cdnjs.cloudflare.com/**', r => r.fulfill({ contentType: 'text/css', body: '' }));
            await page.route('https://esm.sh/**', r => r.fulfill({ contentType: 'application/javascript', body: 'export class RetellClient {}' }));
            await page.addInitScript(() => localStorage.setItem('access_token', 'tok'));
            const state = { patches: [], mode: 'screen_and_notify', secondary: '' };
            await page.route('**/api/**', route => {
                const request = route.request();
                const path = new URL(request.url()).pathname;
                const json = (data, status = 200) => route.fulfill({ status, json: data });
                if (path === '/api/rootcall/config/1' && request.method() === 'PATCH') {
                    const body = request.postDataJSON(); state.patches.push(body);
                    if (body.transfer_number === '555') return json({ detail: 'Enter a valid phone number in international format.' }, 422);
                    if (body.call_handling_mode) state.mode = body.call_handling_mode;
                    if (body.transfer_number) state.secondary = '+14075550188';
                    return json({ success: true });
                }
                const map = {
                    '/api/auth/me': { id: 1, email: 'o@example.com', full_name: 'Jordan Green', next_url: '/static/client-portal.html' },
                    '/api/rootcall/voice-options': { voices: [] },
                    '/api/rootcall/my-number': { has_number: true, number: '+12025550100' },
                    '/api/rootcall/stats/1': { spam_blocked: 0, calls_screened: 0, trusted_calls: 0, total_calls: 0 },
                    '/api/rootcall/config/1': { line_configured: true, client_cell: '+12025550199', trusted_contacts: [], trusted_routing_enabled: true, voice_id: '',
                        call_handling_mode: state.mode, transfer_number: state.secondary, live_transfer_available: available, email_alerts_enabled: true, sms_hide_details: true },
                    '/api/rootcall/calls/1': [],
                    '/api/rootcall/live-calls': [],
                    '/api/payments/status': { managed: true, status: 'active', needs_attention: false, cancel_at_period_end: false, service_policy: 'warnings_only' },
                };
                return path in map ? json(map[path]) : json({}, 500);
            });
            await page.goto(`${baseURL}/static/client-portal.html`);
            await page.waitForFunction(() => typeof dashboardLoading !== 'undefined' && !dashboardLoading && CLIENT_ID === 1);
            await page.evaluate(() => showPage('settings'));
            assert.equal(await page.locator('#mode-notify').isChecked(), true, 'notify is the default');
            assert.equal(await page.locator('#hide-sms-details').isChecked(), true, 'private text alerts by default');
            assert.equal(await page.locator('#secondary-wrap').isVisible(), false);
            assert.equal(await page.locator('#mode-transfer').isDisabled(), !available);
            assert.equal(await page.locator('#transfer-addon-note').isVisible(), !available);
            if (available) {
                await page.locator('#mode-transfer').check();
                await page.locator('#secondary-wrap').waitFor();
                await page.locator('#secondary-number').fill('555');
                await page.getByRole('button', { name: 'Save call handling' }).click();
                await page.getByText(/Enter a valid phone number/).waitFor();
                await page.locator('#secondary-number').fill('(407) 555-0188');
                await page.getByRole('button', { name: 'Save call handling' }).click();
                await page.getByText('Call handling saved').waitFor();
                assert.deepEqual(state.patches.at(-1), { call_handling_mode: 'screen_and_transfer', transfer_number: '(407) 555-0188' });
                await page.locator('#mode-notify').check();
                await page.getByRole('button', { name: 'Save call handling' }).click();
                await page.waitForFunction(() => document.getElementById('mode-notify').checked);
                assert.deepEqual(state.patches.at(-1), { call_handling_mode: 'screen_and_notify' });
            }
            await page.locator('#hide-sms-details').uncheck();
            await page.getByText('Alert settings saved').waitFor();
            assert.deepEqual(state.patches.at(-1), { email_alerts_enabled: true, sms_hide_details: false });
            assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, 'no horizontal overflow');
            assert.deepEqual(errors, []);
            await page.close();
        }
        console.log('PASS call handling settings');
    } finally {
        await browser.close();
    }
})();

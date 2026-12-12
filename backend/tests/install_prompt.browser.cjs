const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || '@playwright/test');
const baseURL = process.env.ROOTCALL_PREVIEW_URL || 'http://127.0.0.1:8765';

const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1';
const ANDROID = 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36';
const DESKTOP = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36';

async function open(browser, { userAgent, width = 390, init = '', context }) {
    const ctx = context || await browser.newContext({ viewport: { width, height: 900 }, userAgent });
    const page = await ctx.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.route('https://fonts.googleapis.com/**', r => r.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('https://fonts.gstatic.com/**', r => r.abort());
    await page.route('https://cdnjs.cloudflare.com/**', r => r.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('https://esm.sh/**', r => r.fulfill({ contentType: 'application/javascript', body: 'export class RetellClient {}' }));
    await page.addInitScript('localStorage.getItem("access_token") || localStorage.setItem("access_token", "tok");' + init);
    await page.route('**/api/**', route => {
        const path = new URL(route.request().url()).pathname;
        const map = {
            '/api/auth/me': { id: 1, email: 'o@example.com', full_name: 'Jordan Green', next_url: '/static/client-portal.html' },
            '/api/rootcall/voice-options': { voices: [] }, '/api/rootcall/my-number': { has_number: true, number: '+12025550100' },
            '/api/rootcall/stats/1': { spam_blocked: 0, calls_screened: 0, trusted_calls: 0, total_calls: 0 },
            '/api/rootcall/config/1': { line_configured: true, client_cell: '+12025550199', trusted_contacts: [], trusted_routing_enabled: true, voice_id: '' },
            '/api/rootcall/calls/1': [], '/api/rootcall/live-calls': [], '/api/push/config': { enabled: false, public_key: '', devices: 0 },
            '/api/payments/status': { managed: true, status: 'active', needs_attention: false, cancel_at_period_end: false, service_policy: 'warnings_only' },
        };
        return path in map ? route.fulfill({ json: map[path] }) : route.fulfill({ status: 500, json: {} });
    });
    await page.goto(`${baseURL}/static/client-portal.html`);
    await page.waitForFunction(() => typeof dashboardLoading !== 'undefined' && !dashboardLoading && CLIENT_ID === 1);
    return { page, errors, ctx };
}

(async () => {
    const browser = await chromium.launch({ headless: true });
    try {
        // iPhone: steps, no install button, "Not now" hides it and it stays hidden after a reload
        let { page, errors, ctx } = await open(browser, { userAgent: IPHONE });
        const prompt = page.getByRole('region', { name: 'Add RootCaller to your Home Screen' });
        await prompt.waitFor();
        await prompt.getByText('Tap the Share button').waitFor();
        assert.equal(await page.getByRole('button', { name: 'Install RootCaller' }).isVisible(), false);
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, 'no horizontal overflow');
        await page.getByRole('button', { name: 'Not now' }).click();
        assert.equal(await prompt.count(), 0);
        await page.reload();
        await page.waitForFunction(() => typeof dashboardLoading !== 'undefined' && !dashboardLoading && CLIENT_ID === 1);
        assert.equal(await prompt.count(), 0, 'stays hidden after dismissing');
        assert.deepEqual(errors, []);
        await ctx.close();

        // Android with the browser's install prompt available: one-tap install button
        ({ page, errors, ctx } = await open(browser, { userAgent: ANDROID, init: `
            window.__prompted = 0;
            window.addEventListener('load', () => setTimeout(() => {
                const e = new Event('beforeinstallprompt'); e.prompt = () => { window.__prompted++; }; e.userChoice = Promise.resolve({ outcome: 'accepted' });
                window.dispatchEvent(e);
            }, 0));` }));
        await page.getByRole('button', { name: 'Install RootCaller' }).waitFor();
        assert.equal(await page.locator('.rc-install').getByText('Tap the menu button').isVisible(), false);
        await page.getByRole('button', { name: 'Install RootCaller' }).click();
        assert.equal(await page.evaluate(() => window.__prompted), 1);
        assert.deepEqual(errors, []);
        await ctx.close();

        // Android without an install event: manual steps
        ({ page, ctx } = await open(browser, { userAgent: ANDROID }));
        await page.locator('.rc-install').getByText('Tap Install app, or Add to Home screen.').waitFor();
        await ctx.close();

        // already installed (opened from the Home Screen): nothing shown
        ({ page, ctx } = await open(browser, { userAgent: IPHONE, init: 'Object.defineProperty(navigator, "standalone", { value: true });' }));
        assert.equal(await page.locator('.rc-install').count(), 0);
        await ctx.close();

        // desktop: nothing shown
        ({ page, ctx } = await open(browser, { userAgent: DESKTOP, width: 1200 }));
        assert.equal(await page.locator('.rc-install').count(), 0);
        await ctx.close();
        console.log('PASS install prompt');
    } finally {
        await browser.close();
    }
})();

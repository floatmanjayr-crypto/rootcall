const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || '@playwright/test');
const baseURL = process.env.ROOTCALL_PREVIEW_URL || 'http://127.0.0.1:8765';

(async () => {
    const browser = await chromium.launch({ headless: true });
    try {
        for (const width of [1200, 390]) {
            const page = await browser.newPage({ viewport: { width, height: 900 } });
            const errors = [];
            page.on('pageerror', e => errors.push(e.message));
            await page.route('https://fonts.googleapis.com/**', r => r.fulfill({ contentType: 'text/css', body: '' }));
            await page.route('https://fonts.gstatic.com/**', r => r.abort());
            await page.route('https://cdnjs.cloudflare.com/**', r => r.fulfill({ contentType: 'text/css', body: '' }));
            await page.route('https://esm.sh/**', r => r.fulfill({ contentType: 'application/javascript', body: 'export class RetellClient {}' }));
            await page.addInitScript(() => localStorage.setItem('access_token', 'tok'));
            const state = { bodies: [], contacts: [] };
            await page.route('**/api/**', route => {
                const request = route.request();
                const path = new URL(request.url()).pathname;
                const json = (data, status = 200) => route.fulfill({ status, json: data });
                if (path === '/api/rootcall/trusted-contacts/1/bulk') {
                    const body = request.postDataJSON(); state.bodies.push(body);
                    if (body.text && body.text.includes('FAIL')) return json({ detail: 'We could not find any phone numbers in that.' }, 422);
                    state.contacts = ['+14075550101', '+14075550102'];
                    return json({ success: true, added: 2, already_saved: 1, invalid: 1, own_numbers: 0, over_limit: 0, total: 2, limit: 500 });
                }
                const map = {
                    '/api/auth/me': { id: 1, email: 'o@example.com', full_name: 'Jordan Green', next_url: '/static/client-portal.html' },
                    '/api/rootcall/voice-options': { voices: [] },
                    '/api/rootcall/my-number': { has_number: true, number: '+12025550100' },
                    '/api/rootcall/stats/1': { spam_blocked: 0, calls_screened: 0, trusted_calls: 0, total_calls: 0 },
                    '/api/rootcall/config/1': { line_configured: true, client_cell: '+12025550199', trusted_contacts: state.contacts, trusted_routing_enabled: true, voice_id: '' },
                    '/api/rootcall/calls/1': [],
                    '/api/rootcall/live-calls': [],
                    '/api/payments/status': { managed: true, status: 'active', needs_attention: false, cancel_at_period_end: false, service_policy: 'warnings_only' },
                };
                return path in map ? json(map[path]) : json({}, 500);
            });
            await page.goto(`${baseURL}/static/client-portal.html`);
            await page.waitForFunction(() => typeof dashboardLoading !== 'undefined' && !dashboardLoading && CLIENT_ID === 1);
            await page.evaluate(() => showPage('contacts'));
            assert.equal(await page.locator('#pick-contacts-btn').isVisible(), false, 'picker hidden where unsupported');

            // nothing chosen
            await page.getByRole('button', { name: 'Import contacts' }).click();
            await page.getByText('Choose a contacts file or paste a list first').waitFor();
            assert.equal(state.bodies.length, 0);

            // server error is shown
            await page.locator('#bulk-contacts-text').fill('FAIL');
            await page.getByRole('button', { name: 'Import contacts' }).click();
            await page.getByText(/Could not import contacts: We could not find any phone numbers/).waitFor();

            // file upload
            await page.locator('#bulk-contacts-text').fill('');
            await page.locator('#bulk-contacts-file').setInputFiles({
                name: 'contacts.vcf', mimeType: 'text/vcard',
                buffer: Buffer.from('BEGIN:VCARD\nFN:Mom\nTEL:407-555-0101\nEND:VCARD\n') });
            await page.getByRole('button', { name: 'Import contacts' }).click();
            await page.getByText(/2 added, 1 already saved, 1 skipped/).waitFor();
            assert.match(state.bodies.at(-1).text, /FN:Mom/);
            await page.waitForFunction(() => document.querySelectorAll('#contacts-list [data-remove-contact]').length === 2);
            assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, 'no horizontal overflow');
            assert.deepEqual(errors, []);
            await page.close();
        }
    } finally {
        await browser.close();
    }
})();

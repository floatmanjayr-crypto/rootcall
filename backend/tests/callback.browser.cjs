const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || '@playwright/test');
const baseURL = process.env.ROOTCALL_PREVIEW_URL || 'http://127.0.0.1:8765';

(async () => {
    const browser = await chromium.launch();
    try {
        for (const width of [1280, 390]) {
            const context = await browser.newContext({ viewport: { width, height: 900 }, timezoneId: 'America/Chicago' });
            const page = await context.newPage();
            const errors = [];
            page.on('pageerror', e => errors.push(e.message));
            await page.route('https://fonts.*/**', r => r.abort());
            await page.addInitScript(() => localStorage.setItem('access_token', 'tok'));
            const world = { posts: [], deletes: [], booked: [{ id: 4, phone: '+14075550100', preferred_date: '2026-12-02', window_label: '12pm to 5pm', time_window: 'afternoon' }] };
            await page.route('**/api/**', async route => {
                const request = route.request(); const path = new URL(request.url()).pathname; const method = request.method();
                if (path === '/api/auth/me') return route.fulfill({ json: { id: 7, email: 'o@example.com', full_name: 'O' } });
                if (path === '/api/rootcall/config/7') return route.fulfill({ json: { client_cell: '+14075550199' } });
                if (path === '/api/rootcall/callback-request' && method === 'GET') return route.fulfill({ json: { requests: world.booked } });
                if (path === '/api/rootcall/callback-request' && method === 'POST') {
                    const body = JSON.parse(request.postData()); world.posts.push(body);
                    if (body.notes === 'FAIL') return route.fulfill({ status: 409, json: { detail: 'You already have several callbacks scheduled.' } });
                    return route.fulfill({ status: 201, json: { id: 9, phone: '+14075550199', preferred_date: body.preferred_date, window_label: '9am to 12pm', time_window: body.time_window } });
                }
                if (path.startsWith('/api/rootcall/callback-request/') && method === 'DELETE') { world.deletes.push(path); world.booked = []; return route.fulfill({ json: { cancelled: true } }); }
                return route.fulfill({ status: 500, json: { detail: 'unexpected ' + path } });
            });
            await page.goto(`${baseURL}/static/callback.html?topic=forwarding`);
            await page.getByRole('heading', { name: 'Request a callback' }).waitFor();
            assert.equal(await page.locator('#topic').inputValue(), 'forwarding');
            await page.waitForFunction(() => document.getElementById('phone').value === '4075550199');
            assert.match(await page.locator('#zone').innerText(), /America\/Chicago/);
            await page.getByText(/12pm to 5pm to \+14075550100/).waitFor();

            await page.locator('#phone').fill('555');
            await page.getByRole('button', { name: 'Request callback' }).click();
            await page.getByText('Enter the phone number we should call').waitFor();
            assert.equal(world.posts.length, 0);

            await page.locator('#phone').fill('(407) 555-0199');
            await page.locator('#window').selectOption('morning');
            await page.locator('#notes').fill('Verizon, not sure which code');
            await page.getByRole('button', { name: 'Request callback' }).click();
            await page.getByText(/Requested\. We will call 4075550199/).waitFor();
            assert.equal(world.posts[0].timezone, 'America/Chicago');
            assert.equal(world.posts[0].time_window, 'morning');
            assert.equal(world.posts[0].topic, 'forwarding');
            assert.equal(world.posts[0].notes, 'Verizon, not sure which code');

            await page.locator('#notes').fill('FAIL');
            await page.getByRole('button', { name: 'Request callback' }).click();
            await page.getByText('You already have several callbacks scheduled.').waitFor();

            await page.getByRole('button', { name: /Cancel callback on/ }).click();
            await page.getByText('Callback cancelled.').waitFor();
            assert.deepEqual(world.deletes, ['/api/rootcall/callback-request/4']);
            assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, 'no horizontal overflow');
            assert.deepEqual(errors, []);
            await context.close();
            console.log(`PASS ${width}px: callback request, validation, error, cancel`);
        }
    } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exit(1); });

const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || '@playwright/test');

const baseURL = process.env.ROOTCALL_PREVIEW_URL || 'http://127.0.0.1:8765';
const shots = process.env.ROOTCALL_SHOTS || '';

const CHECKOUT = [
    ['terms', 'Terms of Service', 'Agreement governing use of RootCaller.'],
    ['privacy', 'Privacy Policy', 'How we collect, use and share your information.'],
    ['billing', 'Subscription & Billing Agreement', 'Agreement to your selected subscription and usage charges.'],
    ['acceptable-use', 'Acceptable Use & Customer Compliance Policy', 'Agreement to use RootCaller lawfully.'],
];
const SETUP = [
    ['recording', 'Call Recording & Monitoring Authorization', 'Authorization for the recording features you enable.'],
    ['ai-disclosure', 'AI Voice & Call Screening Disclosure', 'Acknowledgment of AI answering.'],
    ['number-forwarding', 'Telephone Number & Call Forwarding Authorization', 'Permission to route calls.'],
    ['third-party', 'Third-Party Services & Data Processing Disclosure', 'Telnyx, Retell and other providers.'],
    ['emergency', 'Emergency Services Disclosure', 'RootCaller is not an emergency service.'],
];
const docs = rows => rows.map(([key, title, summary]) => ({ key, title, summary, accepted: false }));

async function newPage(browser, width, world) {
    const context = await browser.newContext({ viewport: { width, height: 900 } });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.route('https://fonts.googleapis.com/**', r => r.fulfill({ contentType: 'text/css', body: '' }));
    await page.route('https://fonts.gstatic.com/**', r => r.abort());
    await page.route('https://checkout.stripe.test/**', r => r.fulfill({ contentType: 'text/html', body: '<title>stripe</title>' }));
    await page.addInitScript(() => localStorage.setItem('access_token', 'tok'));
    await page.route('**/api/**', async route => {
        const request = route.request();
        const path = new URL(request.url()).pathname;
        const body = request.postData() ? JSON.parse(request.postData()) : {};
        world.calls.push(`${request.method()} ${path}`);
        const json = (data, status = 200) => route.fulfill({ status, json: data });
        if (path === '/api/legal/status') return json({ version: '2026-11-22', stage: world.stage, all_accepted: false,
            documents: docs(world.stage === 'setup' ? [...CHECKOUT, ...SETUP] : CHECKOUT).map(d => ({ ...d, accepted: world.stage === 'setup' && CHECKOUT.some(c => c[0] === d.key) })) });
        if (path.startsWith('/api/legal/documents/')) return json({ key: 'terms', title: 'Terms of Service', version: '2026-11-22',
            text: '# RootCaller Terms of Service\n\n**Effective Date:** November 22, 2026\n\n### 1. Description of Services\n\nRootCaller provides screening.\n\n- Automated AI answering.\n- Call forwarding.\n' });
        if (path === '/api/legal/accept') {
            world.accepts.push(body);
            if (world.failAccept) { world.failAccept = false; return json({ detail: 'Please accept every required agreement. Missing: Privacy Policy.' }, 422); }
            return json({ all_accepted: true, next_url: '/static/client-portal.html' });
        }
        if (path === '/api/payments/create-checkout') { world.checkouts.push(body); return json({ checkout_url: 'https://checkout.stripe.test/cs_1' }); }
        return json({ detail: 'unexpected ' + path }, 500);
    });
    return { page, errors, context };
}

const fresh = stage => ({ stage, calls: [], accepts: [], checkouts: [], failAccept: false });

(async () => {
    const browser = await chromium.launch();
    try {
        {
            const world = fresh('checkout');
            const { page, errors, context } = await newPage(browser, 1100, world);
            await page.goto(`${baseURL}/static/agreements.html?plan=essential`);
            await page.waitForSelector('#list input[type=checkbox]');
            assert.equal(await page.locator('#list input[type=checkbox]').count(), 4, 'four account agreements before payment');
            assert.equal(await page.locator('#continue').isDisabled(), true);
            assert.match(await page.locator('#tally').innerText(), /^0 of 4 required agreements accepted$/);
            assert.equal(await page.locator('#optional').isVisible(), true, 'marketing is offered before payment');
            assert.equal(await page.locator('#marketing').isChecked(), false, 'marketing is never pre-checked');

            await page.getByRole('button', { name: /Read full document: Terms of Service/ }).click();
            await page.waitForSelector('#reader[open] h3');
            assert.equal(await page.locator('#reader-body h3').first().innerText(), '1. Description of Services');
            assert.equal(await page.locator('#reader-body li').count(), 2);
            await page.keyboard.press('Escape');
            assert.equal(await page.evaluate(() => document.activeElement.textContent), 'Read full document');

            for (const box of await page.locator('#list input[type=checkbox]').all()) await box.check();
            assert.equal(await page.locator('#continue').isDisabled(), false);
            assert.match(await page.locator('#tally').innerText(), /^4 of 4/);
            if (shots) await page.screenshot({ path: `${shots}/agreements-desktop.png`, fullPage: true });

            await page.locator('#continue').click();
            await page.waitForURL('https://checkout.stripe.test/**');
            assert.deepEqual(world.accepts[0].accepted.sort(), CHECKOUT.map(c => c[0]).sort());
            assert.equal(world.accepts[0].marketing, false);
            assert.deepEqual(world.checkouts, [{ tier: 'essential' }]);
            assert.deepEqual(errors, []);
            await context.close();
        }
        {
            const world = fresh('checkout');
            world.failAccept = true;
            const { page, context } = await newPage(browser, 390, world);
            await page.goto(`${baseURL}/static/agreements.html?plan=essential`);
            await page.waitForSelector('#list input[type=checkbox]');
            await page.locator('#all').click();
            await page.locator('#marketing').check();
            await page.locator('#continue').click();
            await page.waitForSelector('#error:not([hidden])');
            assert.match(await page.locator('#error').innerText(), /Missing: Privacy Policy/);
            assert.equal(await page.locator('#continue').isDisabled(), false, 'can retry after a failure');
            assert.equal(world.checkouts.length, 0, 'no checkout when saving the agreements failed');
            const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
            assert.ok(overflow <= 0, 'no horizontal scroll on mobile');
            if (shots) await page.screenshot({ path: `${shots}/agreements-mobile.png`, fullPage: true });
            await page.locator('#continue').click();
            await page.waitForURL('https://checkout.stripe.test/**');
            assert.equal(world.accepts[1].marketing, true);
            assert.equal(world.checkouts.length, 1, 'checkout starts once the agreements are saved');
            await context.close();
        }
        {
            const world = fresh('setup');
            const { page, context } = await newPage(browser, 1100, world);
            await page.goto(`${baseURL}/static/agreements.html`);
            await page.waitForSelector('#list input[type=checkbox]');
            assert.match(await page.locator('#heading').innerText(), /before you choose your number/i);
            assert.equal(await page.locator('#list input[type=checkbox]').count(), 9);
            assert.equal(await page.locator('#list input:checked').count(), 4, 'earlier agreements stay checked');
            assert.equal(await page.locator('#optional').isVisible(), false, 'marketing only asked once, before payment');
            await page.locator('#all').click();
            await page.locator('#continue').click();
            await page.waitForURL('**/static/setup.html');
            assert.equal(world.checkouts.length, 0);
            await context.close();
        }
        console.log('agreements.browser: all scenarios passed');
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exit(1); });

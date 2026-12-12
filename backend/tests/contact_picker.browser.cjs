const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || '@playwright/test');
(async () => {
  const b = await chromium.launch(); const page = await b.newPage({ viewport:{width:390,height:900}});
  const errors=[]; page.on('pageerror',e=>errors.push(e.message));
  await page.route('https://**', r => r.request().url().includes('127.0.0.1') ? r.continue() : r.fulfill({contentType:'text/css',body:''}));
  await page.addInitScript(() => { localStorage.setItem('access_token','tok');
    navigator.contacts = { select: async () => [{name:['Mom'],tel:['407-555-0101','407-555-0102']},{name:[],tel:['407-555-0103']}] }; });
  let sent;
  await page.route('**/api/**', route => { const p=new URL(route.request().url()).pathname;
    if (p.endsWith('/bulk')) { sent=route.request().postDataJSON(); return route.fulfill({json:{added:3,already_saved:0,invalid:0,own_numbers:0,over_limit:0,total:3,limit:500}}); }
    const m={'/api/auth/me':{id:1,email:'o@e.com',full_name:'J',next_url:'/static/client-portal.html'},'/api/rootcall/voice-options':{voices:[]},'/api/rootcall/my-number':{has_number:true,number:'+12025550100'},'/api/rootcall/stats/1':{},'/api/rootcall/config/1':{line_configured:true,client_cell:'+12025550199',trusted_contacts:[],trusted_routing_enabled:true,voice_id:''},'/api/rootcall/calls/1':[],'/api/rootcall/live-calls':[],'/api/payments/status':{managed:true,status:'active'}};
    return route.fulfill({status:p in m?200:500,json:m[p]||{}}); });
  await page.goto('' + (process.env.ROOTCALL_PREVIEW_URL || 'http://127.0.0.1:8765') + '/static/client-portal.html');
  await page.waitForFunction(() => typeof dashboardLoading !== 'undefined' && !dashboardLoading && CLIENT_ID === 1);
  await page.evaluate(() => showPage('contacts'));
  await page.getByRole('button', { name: 'Choose from my phone' }).click();
  await page.getByText(/3 added/).waitFor();
  assert.equal(sent.contacts.length, 3); assert.equal(sent.contacts[0].name, 'Mom');
  assert.deepEqual(errors, []); await b.close(); console.log('PASS picker');
})();

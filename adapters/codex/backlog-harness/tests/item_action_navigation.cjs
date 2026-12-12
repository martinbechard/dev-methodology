/* Real delayed HTTP requests and durable file-provider outcomes; no live backlog mutation. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium, expect} = require('playwright/test');
const base = process.env.DASHBOARD_URL, root = process.env.FIXTURE_PROJECT;
const touch = name => fs.writeFileSync(path.join(root, name), '');
const remove = name => fs.rmSync(path.join(root, name), {force:true});
const arrivals = () => fs.existsSync(path.join(root,'arrivals.jsonl')) ? fs.readFileSync(path.join(root,'arrivals.jsonl'),'utf8').trim().split('\n').length : 0;
(async () => {
 const browser = await chromium.launch({headless:true,executablePath:process.env.CHROME_EXECUTABLE,channel:process.env.CHROME_EXECUTABLE?undefined:"chrome"});
 const errors=[];
 try {
  const context = await browser.newContext({viewport:{width:1440,height:1000}});
  const page = await context.newPage();
  page.on('pageerror', e => errors.push(e.message));
  const detail = page.locator('#detail');
  async function open(id, state) {
   await page.getByRole('button',{name:`Filter work items: ${state}`,exact:true}).click();
   await page.getByRole('searchbox',{name:'Search work items'}).fill(id);
   await page.locator('#items .item-row').first().click();
  }
  async function noConflicts() {
   const active = await detail.locator('.delivery-actions button, .decision-form button').evaluateAll(nodes => nodes.filter(n => !n.disabled && /^(Accept delivery|Request changes|Create follow-up|Submit decision|Retry saved answer|Retry saved request|Send feedback|Create Ready follow-up|Save comment and retry)$/.test(n.textContent.trim())).length);
   assert.equal(active,0);
   assert(await page.getByRole('button',{name:'Filter work items: Ready',exact:true}).isEnabled());
  }
  await page.goto(base);
  for (const family of ['accept','answer']) for (const navigation of ['spa','page','receipt-failure']) {
   const id=`nav-${family}-${navigation}`, before=arrivals();
   remove('admit'); remove('release');
   await open(id, family==='accept'?'Awaiting acceptance':'Needs action');
   if (family==='answer') {
    await detail.getByRole('radio',{name:/^Write an answer/}).check();
    await detail.getByLabel('Your answer',{exact:true}).fill(`Retain exact answer — ${id}`);
   }
   const button=detail.getByRole('button',{name:family==='accept'?'Accept delivery':'Submit decision',exact:true});
   // Two synchronous activations challenge the guard before React has rendered pending state.
   await button.evaluate(node => { node.click(); node.click(); });
   await noConflicts();
   await page.keyboard.press('Enter');
   if (navigation!=='spa') {
    await page.goto(base+'/health');
    // Return before the server even reads the request: the local receipt must lock the form.
    await page.goto(base); await open(id, family==='accept'?'Awaiting acceptance':'Needs action');
    await noConflicts();
    await page.goto(base+'/health');
   } else {
    await page.getByRole('button',{name:'Filter work items: Ready',exact:true}).click();
    // Filters retain the published lifecycle while the detail shows submission progress.
    await open(id, family==='accept'?'Awaiting acceptance':'Needs action'); await noConflicts();
    if (family==='answer') await expect(detail.getByRole('heading',{name:'Applying your answer',exact:true})).toBeVisible();
    if (process.env.ACTION_SCREENSHOTS && family==='accept') {
     await detail.locator(".delivery-actions").scrollIntoViewIfNeeded();
     await page.screenshot({path:path.join(process.env.ACTION_SCREENSHOTS,'pending-actions-desktop.png')});
    }
    await page.getByRole('button',{name:'Filter work items: Ready',exact:true}).click();
   }
   if(navigation==='receipt-failure') {
    fs.rmSync(path.join(root,'.agent-ops','dashboard-submissions'),{recursive:true,force:true});
    fs.writeFileSync(path.join(root,'.agent-ops','dashboard-submissions'),'Controlled receipt storage failure');
   }
   touch('admit');
   await expect.poll(arrivals).toBe(before+1);
   const jobRoot=path.join(root,'.agent-ops',family==='accept'?'dashboard-delivery-actions':'dashboard-decisions');
   let job;
   await expect.poll(() => {
    if (!fs.existsSync(jobRoot)) return false;
    job=fs.readdirSync(jobRoot).find(name => {
     try {return JSON.parse(fs.readFileSync(path.join(jobRoot,name,'request.json'),'utf8')).item_id===id;} catch {return false;}
    }); return Boolean(job);
   }).toBe(true);
   touch('release');
   const record=path.join(root,'backlog',family==='accept'?'completed-backlog/features':'feature-backlog',id+'.md');
   await expect.poll(() => fs.existsSync(record) && fs.readFileSync(record,'utf8').includes(`Status: ${family==='accept'?'Completed':'Ready'}`),{timeout:20000}).toBe(true);
   const content=fs.readFileSync(record,'utf8');
   if (family==='answer') assert(content.includes(`Retain exact answer — ${id}`));
   else assert.equal((content.match(/## Delivery Action Receipt/g)||[]).length,1);
   assert.equal(arrivals(),before+1);
   // The authoritative update above occurred while the originating view was absent.
   await expect.poll(() => JSON.parse(fs.readFileSync(path.join(jobRoot,job,'result.json'),'utf8')).persisted,{timeout:30000}).toBe(true);
   await page.request.get(`${base}/api/${family==='accept'?'delivery-actions':'decisions'}/${job}`);
   await page.goto(base); await open(id,family==='accept'?'Completed':'Ready');
   assert.equal(await detail.getByRole('button',{name:family==='accept'?'Accept delivery':'Submit decision',exact:true}).count(),0);
   await expect(detail.getByText(/Result unconfirmed|couldn.t confirm/)).toHaveCount(0);
   console.log(`PASS ${id}: one durable transition while away, exact input, restored outcome`);
   if(navigation==='receipt-failure') fs.rmSync(path.join(root,'.agent-ops','dashboard-submissions'));

  }
  // A definite HTTP rejection permits an ordinary retry with the exact preserved input.
  for (const family of ['accept','answer']) {
   const id=`nav-${family}-failure`, endpoint=family==='accept'?'/api/delivery-actions':'/api/decisions';
   await open(id, family==='accept'?'Awaiting acceptance':'Needs action');
   if (family==='answer') {await detail.getByRole('radio',{name:/^Write an answer/}).check();await detail.getByLabel('Your answer',{exact:true}).fill('Preserved retry answer');}
   remove('admit'); touch('reject');
   const button=detail.getByRole('button',{name:family==='accept'?'Accept delivery':'Submit decision',exact:true});
   await button.click();
   await page.goto(base+'/health'); touch('admit');
   await expect.poll(() => {
    const directory=path.join(root,'.agent-ops','dashboard-submissions');
    return fs.existsSync(directory) && fs.readdirSync(directory).some(name => JSON.parse(fs.readFileSync(path.join(directory,name),'utf8')).http_status===400);
   }).toBe(true);
   await page.goto(base); await open(id, family==='accept'?'Awaiting acceptance':'Needs action');
   await detail.getByText(/Controlled rejection before mutation/).waitFor();
   await expect(button).toBeEnabled();
   if (family==='answer') assert.equal(await detail.getByLabel('Your answer',{exact:true}).inputValue(),'Preserved retry answer');
   remove('reject');touch('admit');touch('release');
   await button.click();
   const record=path.join(root,'backlog',family==='accept'?'completed-backlog/features':'feature-backlog',id+'.md');
   await expect.poll(()=>fs.existsSync(record) && fs.readFileSync(record,'utf8').includes(`Status: ${family==='accept'?'Completed':'Ready'}`),{timeout:20000}).toBe(true);
   if(family==='answer') assert(fs.readFileSync(record,'utf8').includes('Preserved retry answer'));
   await page.getByRole('button',{name:'Refresh',exact:true}).click();
   await open(id,family==='accept'?'Completed':'Ready');
   await expect(detail.getByText(/Result unconfirmed|couldn.t confirm/)).toHaveCount(0);
   console.log(`PASS ${id}: failure reported and input-preserving retry`);
  }
  for (const family of ['accept','answer']) {
   const id=`nav-${family}-response-loss`, endpoint=family==='accept'?'/api/delivery-actions':'/api/decisions';
   await open(id,family==='accept'?'Awaiting acceptance':'Needs action');touch('admit');touch('reject');
   if(family==='answer') {await detail.getByRole('radio',{name:/^Write an answer/}).check();await detail.getByLabel('Your answer',{exact:true}).fill('Preserve after lost response');}
   await page.route('**'+endpoint,async route=>{await route.fetch();await route.abort('failed');});
   await detail.getByRole('button',{name:family==='accept'?'Accept delivery':'Submit decision',exact:true}).click();
   await detail.getByText(/Controlled rejection before mutation/).waitFor();
   await expect(detail.getByRole('button',{name:family==='accept'?'Accept delivery':'Submit decision',exact:true})).toBeEnabled();
   if(family==='answer') assert.equal(await detail.getByLabel('Your answer',{exact:true}).inputValue(),'Preserve after lost response');
   await page.unroute('**'+endpoint);remove('reject');
   console.log(`PASS ${id}: exact rejection receipt recovered without reload`);
  }
  // Every remaining item mutation uses the same pending guard and captured input.
  for (const kind of ['changes', 'followup', 'blocked']) {
   const id=`nav-${kind}`, before=arrivals();remove('admit');remove('release');
   await open(id,kind==='blocked'?'Blocked':'Awaiting acceptance');
   if(kind==='changes') {
    await detail.getByRole('button',{name:'Request changes',exact:true}).click();
    await detail.getByLabel('What needs to change?',{exact:true}).fill('Keep navigation available');
   } else if(kind==='followup') {
    await detail.getByRole('button',{name:'Create follow-up',exact:true}).click();
    await detail.getByLabel('Follow-up title',{exact:true}).fill('Retain navigation coverage');
    await detail.getByLabel('Requested work',{exact:true}).fill('Verify all item actions');
   } else {
    await detail.getByRole('button',{name:'Add comment and retry',exact:true}).click();
    await detail.getByLabel('Comment to help unblock this item',{exact:true}).fill('The controlled outage has ended');
   }
   const label={changes:'Send feedback',followup:'Create Ready follow-up',blocked:'Save comment and retry'}[kind];
   await detail.getByRole('button',{name:label,exact:true}).evaluate(node=>{node.click();node.click();});
   await noConflicts();
   if(kind!=='blocked') assert.equal(await detail.locator('.delivery-action-form :is(input,textarea,select):enabled').count(),0);
   await page.getByRole('button',{name:'Filter work items: Ready',exact:true}).click();touch('admit');
   await expect.poll(arrivals).toBe(before+1);touch('release');
   const jobRoot=path.join(root,'.agent-ops',kind==='blocked'?'dashboard-decisions':'dashboard-delivery-actions');
   await expect.poll(()=>{
    for(const name of fs.readdirSync(jobRoot)) {
     try {const result=JSON.parse(fs.readFileSync(path.join(jobRoot,name,'result.json'),'utf8'));if(result.item_id===id && result.persisted===true)return true;} catch {}
    } return false;
   },{timeout:20000}).toBe(true);
   assert.equal(arrivals(),before+1);
   await page.goto(base);
   console.log(`PASS ${id}: guarded mutation, disabled input and completion after switching items`);
  }
  const narrow=await browser.newContext({viewport:{width:390,height:844}});
  const mobile=await narrow.newPage();await mobile.goto(base);
  assert(await mobile.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await narrow.close();
  assert.deepEqual(errors,[]);
  await context.close();
 } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});

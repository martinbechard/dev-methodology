/* Copyright (c) 2026 Martin.Bechard@DevConsult.ca
 * AI attribution: Modified with AI assistance.
 * Synthetic HTTP responses isolate human decisions from the real backlog.
 */
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_EXECUTABLE});
 try{
  const page=await browser.newPage(),base=process.env.DASHBOARD_URL;
  assert(base);const data=await(await page.request.get(base+'/api/snapshot')).json();
  const row={...(data.items.find(item=>item.stored_state==='User Action Required') || data.items[0]), stored_state:'User Action Required', effective_state:'User Action Required', acceptance:null, historical_delivery:false};assert(row);
  data.items=[row];data.runtime={available:false};
  const evidence=data.transparency.items.find(item=>item.item_id===row.item_id);
  evidence.user_action={question:'Which implementation should proceed?',options:['A — Keep the current contract','B — Extend the requirements']};
  data.transparency.items=[evidence];data.decisions={enabled:true,csrf:'fixture',bindings:{[row.item_id]:{token:'bound',revision:row.revision,question:evidence.user_action.question}}};
  // Receipts confirm the action; only a new persisted inventory may move its tile.
  const requests=[];
  await page.route(url => url.pathname === '/api/snapshot',r=>r.fulfill({json:data}));
  const identity={binding:'bound',revision:row.revision,question:evidence.user_action.question};
  await page.route('**/api/decisions',async r=>{requests.push(r.request().postDataJSON());await r.fulfill({status:202,json:{job:'fixture',item_id:row.item_id,status:'applied',persisted:true,state:'Ready',revision:row.revision,detail:'Saved the selected answer',request_identity:identity}});});
  await page.route('**/api/decisions/fixture',r=>r.fulfill({json:{job:'fixture',item_id:row.item_id,status:'applied',persisted:true,state:'Ready',revision:row.revision,detail:'Saved the selected answer',request_identity:identity}}));
  await page.addInitScript(()=>{window.EventSource=class extends EventTarget{close(){}};});
  await page.goto(base);await page.getByRole('button',{name:'Filter work items: Needs action',exact:true}).click();
  assert.equal(await page.locator('#detail').getByRole('button',{name:'Allow request',exact:true}).count(),0);
  await page.locator('#detail').getByRole('radio',{name:'B — Extend the requirements',exact:true}).check();
  await page.locator('#detail').getByRole('button',{name:'Submit decision',exact:true}).click();
  await page.getByRole('button',{name:'Filter work items: Needs action',exact:true}).click();
  await page.locator('#detail').getByText('Decision recorded: Saved the selected answer',{exact:true}).waitFor();
  assert.deepEqual(requests,[{binding:'bound',kind:'answer',answer:'B — Extend the requirements'}]);
  assert.equal(await page.locator('#detail').getByRole('button',{name:'Submit decision',exact:true}).count(),0);
  await page.reload();await page.getByRole('button',{name:'Filter work items: Needs action',exact:true}).click();
  await page.locator('#detail').getByRole('radio',{name: /^Write an answer/}).check();
  await page.locator('#detail').getByLabel('Your answer',{exact:true}).fill('My explicit answer');
  await page.getByRole('button',{name:'Refresh',exact:true}).click();
  assert.equal(await page.locator('#detail textarea').inputValue(),'My explicit answer');
  await page.locator('#detail').getByRole('button',{name:'Submit decision',exact:true}).click();
  await page.getByRole('button',{name:'Filter work items: Needs action',exact:true}).click();
  await page.locator('#detail').getByText('Decision recorded: Saved the selected answer',{exact:true}).waitFor();
  assert.equal(requests[1].answer,'My explicit answer');
  await page.reload();await page.getByRole('button',{name:'Filter work items: Needs action',exact:true}).click();
  await page.locator('#detail').getByRole('radio',{name: /^Cancel item/}).check();page.once('dialog',dialog=>dialog.dismiss());await page.locator('#detail').getByRole('button',{name:'Submit decision',exact:true}).click();assert.equal(requests.length,2);
  page.once('dialog',dialog=>dialog.accept());await page.locator('#detail').getByRole('button',{name:'Submit decision',exact:true}).click();
  await page.getByRole('button',{name:'Filter work items: Needs action',exact:true}).click();
  await page.locator('#detail').getByText('Decision recorded: Saved the selected answer',{exact:true}).waitFor();assert.equal(requests[2].kind,'cancel');
  await page.reload();
  await page.getByRole('button',{name:'Filter work items: Needs action',exact:true}).click();
  await page.locator('#items .item-row').click();
  const detail=page.locator('#detail');
  assert.equal(await detail.locator('.detail-section').first().getByRole('heading',{name:'Decision needed',exact:true}).count(),1);
  const questionNode=detail.getByText(evidence.user_action.question,{exact:true}).first();
  const question=await questionNode.textContent();
  await questionNode.evaluate(node=>{const range=document.createRange();range.selectNodeContents(node);const selection=window.getSelection();selection.removeAllRanges();selection.addRange(range);});
  await page.getByRole('button',{name:'Refresh',exact:true}).click();
  await page.waitForFunction(()=>!document.querySelector('#refresh').disabled);
  assert.equal(await page.evaluate(()=>String(window.getSelection())),question);
  assert(await questionNode.evaluate(node=>node.dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true}))));
  await page.evaluate(()=>window.getSelection().removeAllRanges());
  assert.equal(await detail.getByRole('button',{name:'Copy question',exact:true}).count(),1);
  await detail.getByRole('radio',{name:'A — Keep the current contract',exact:true}).check();
  await detail.getByRole('button',{name:'Submit decision',exact:true}).click();
  await page.getByRole('button',{name:'Filter work items: Needs action',exact:true}).click();
  await detail.getByText('Decision recorded: Saved the selected answer',{exact:true}).waitFor();
  assert.equal(requests[3].answer,'A — Keep the current contract');
  await page.setViewportSize({width:390,height:844});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  console.log('PASS selectable options, exact answer, saved draft, duplicate prevention, explicit cancellation, mobile layout');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});

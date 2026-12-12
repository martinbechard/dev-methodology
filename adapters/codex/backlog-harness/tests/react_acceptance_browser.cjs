/* Copyright (c) 2026 Martin.Bechard@DevConsult.ca
 * AI attribution: Modified with AI assistance.
 * React acceptance through public UI and HTTP contracts. Production writes are forbidden.
 * DASHBOARD_URL=http://127.0.0.1:<candidate-port> NODE_PATH=<playwright modules> node this-file
 * REACT_PATH defaults to /react; EVIDENCE_DIR optionally retains browser diagnostics.
 */
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const fs = require('node:fs/promises');
const path = require('node:path');
const base = process.env.DASHBOARD_URL || process.env.BASE_URL;
assert(base, 'DASHBOARD_URL must identify an explicitly owned candidate server');
const target = new URL(process.env.REACT_PATH || (process.env.BASE_URL ? new URL(base).pathname : '/react'), base).href;
const evidenceDir = process.env.EVIDENCE_DIR;
const escape = value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

async function waitForItems(page) {
  await page.locator('#status-cards').waitFor({ timeout: 60000 });
}
async function refresh(page) {
  const response = page.waitForResponse(response => new URL(response.url()).pathname === '/api/snapshot');
  await page.getByRole('button', { name: 'Refresh', exact: true }).click();
  await response;
  await page.waitForFunction(() => ![...document.querySelectorAll('button')].find(b => b.textContent === 'Refresh')?.disabled);
}
async function selectStatus(page, state) {
  const label = state === 'User Action Required' ? 'Needs action' : state === 'Waiting' ? 'Queued' : state;
  await page.getByRole('button', { name: `Filter work items: ${label}`, exact: true }).click();
}
async function assertNarrow(page) {
  await page.setViewportSize({ width: 390, height: 844 });
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Page must not overflow the narrow viewport');
  assert(await page.locator('#detail').isVisible(), 'Selected detail remains available on narrow screens');
}

(async () => {
  const browser = await chromium.launch({ headless: true, executablePath: process.env.CHROME_EXECUTABLE });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  await context.tracing.start({ screenshots: true, snapshots: true });
  let page;
  const errors = [];
  try {
    page = await context.newPage();
    page.on('pageerror', error => errors.push(error.message));
    // Default denial is independent of each fixture handler, preventing accidental live mutations.
    await context.route('**/api/decisions', route => route.abort('blockedbyclient'));
    await context.route('**/api/delivery-actions', route => route.abort('blockedbyclient'));
    const snapshotResponse = await page.request.get(new URL('/api/snapshot', base).href, { timeout: 60000 });
    assert(snapshotResponse.ok(), 'Candidate snapshot endpoint must respond');
    const real = await snapshotResponse.json();
    assert(real.items?.length, 'Acceptance requires populated project data');
    await page.goto(target, { waitUntil: 'domcontentloaded' });
    await waitForItems(page);
    assert.equal(await page.getByRole('tab').count(), 0, 'Status selection must not reintroduce a competing tab bar');
    assert.equal(await page.getByRole('combobox', { name: 'Filter status' }).count(), 0, 'Tiles are the sole status filter');
    assert.equal(await page.locator('#status-cards > article button:not(.settings-cog)').count(), await page.locator('#status-cards > article').count(), 'Every summary card has one accessible status selector');
    assert(await page.locator('#status-cards').isVisible(), 'Summary metrics remain visible below the title');
    const layoutBefore = await page.locator('#detail').evaluate(node => node.parentElement.className);
    // One response-derived inventory is served unchanged so status assertions cannot race the live scheduler.
    const frozen = structuredClone(real);
    frozen.runtime = { available: false, agents: [], outcomes: {} };
    await page.route(url => url.pathname === '/api/snapshot', route => route.fulfill({ json: frozen }));
    await page.route('**/api/live', route => route.fulfill({ json: frozen.runtime }));
    await page.route('**/api/live/events', route => route.abort());
    await page.reload({ waitUntil: 'domcontentloaded' });
    await waitForItems(page);
    for (const state of ['Completed', 'Blocked', 'User Action Required']) {
      const expected = frozen.items.filter(item => item.effective_state === state);
      if (!expected.length) continue;
      await selectStatus(page, state);
      assert.equal(await page.locator('#items .item-row').count(), expected.length, `${state} count matches rows`);
      assert.equal(await page.locator('#detail').evaluate(node => node.parentElement.className), layoutBefore, 'Filtering keeps the same list/detail layout');
      const chosen = await page.locator('#items .item-row').first().innerText();
      const title = expected.find(item => chosen.includes(item.title))?.title;
      assert(title, 'Selected row identifies a real record');
      assert((await page.locator('#detail').innerText()).includes(title), 'Selected details match the visible list');
    }
    await page.getByRole('searchbox', { name: 'Search work items' }).fill('');
    await selectStatus(page, frozen.items[0].effective_state);
    await page.getByRole('searchbox', { name: 'Search work items' }).fill(frozen.items[0].item_id);
    assert.equal(await page.locator('#items .item-row').count(), 1, 'Search matches stable item identity');
    assert((await page.locator('#detail').innerText()).includes(frozen.items[0].title));
    const inspectDescendants = [
      'generate-inspect-ai-evaluation-catalog',
      'integrate-inspect-ai-reporting-evidence',
      'migrate-evaluation-suites-to-inspect-ai',
      'prove-inspect-ai-exceptional-runtime-parity',
      'prove-inspect-ai-multi-agent-identity',
      'prove-inspect-ai-mutation-lifecycle-parity'
    ];
    for (const itemId of inspectDescendants) {
      const descendant = frozen.items.find(candidate => candidate.item_id === itemId);
      const evidence = frozen.transparency.items.find(candidate => candidate.item_id === itemId);
      const cause = descendant?.dependency_blocker;
      assert(descendant && evidence && evidence.dependencies.length, `${itemId} exposes dependency evidence`);
      await selectStatus(page, descendant.effective_state);
      await page.getByRole('searchbox', { name: 'Search work items' }).fill(itemId);
      assert.equal(await page.locator('#items .item-row').count(), 1, `${itemId} is independently addressable`);
      await page.waitForFunction(id => document.querySelector('#detail .item-identity dd')?.textContent === id, itemId);
      const dependencyDetail = await page.locator('#detail').innerText();
      assert(dependencyDetail.includes('Dependencies'));
      if (evidence.dependency_context) {
        assert(dependencyDetail.includes('Dependency status'));
        assert(dependencyDetail.includes(evidence.dependency_context.reason), `${itemId}: expected dependency reason ${JSON.stringify(evidence.dependency_context.reason)} in ${dependencyDetail}`);
      }
      if (cause) {
        assert(dependencyDetail.includes('Actual cause'));
        assert(dependencyDetail.includes(cause.ancestor_item_id));
        assert(dependencyDetail.includes(cause.ancestor_source));
        assert(dependencyDetail.includes(cause.dependency_path.join(' → ')));
      }
    }
    await assertNarrow(page);
    console.log(`PASS populated React workspace: ${real.items.length} records, status filters, causal dependency details, search, narrow layout`);

    // A controlled Waiting fixture proves filtering, detail meaning, refresh stability, and retry exclusion.
    await page.setViewportSize({ width: 1440, height: 1000 });
    const waitingData = structuredClone(frozen);
    const waitingSeed = structuredClone(frozen.items[0]);
    const waitingEvidenceSeed = structuredClone(frozen.transparency.items[0]);
    const waitingItem = {
      ...waitingSeed,
      item_id: 'acceptance-waiting-item',
      title: 'Waiting for a healthy prerequisite',
      stored_state: 'Waiting',
      effective_state: 'Waiting',
      dependency_reason: 'Dependency healthy-prerequisite remains unfinished in Running.',
      dependency_next_action: 'Wait for all dependencies to reach Completed, then promote this item to Ready in its selected queue.',
      dependency_blocker: null,
      dependency_blockers: [],
      dependency_diagnostics: [],
      eligible: false
    };
    const queuedBehindBlocker = {
      ...waitingSeed,
      item_id: 'acceptance-derived-blocked',
      title: 'Downstream item blocked by its actual ancestor',
      stored_state: 'Ready',
      effective_state: 'Waiting',
      dependency_reason: 'Queued behind blocked prerequisite actual-cause.',
      dependency_next_action: 'Resolve actual-cause before reconsidering this item.',
      dependency_blocker: {
        kind: 'intervention_required',
        ancestor_item_id: 'actual-cause',
        ancestor_state: 'Blocked',
        ancestor_source: 'backlog/blocked/actual-cause.md',
        dependency_path: ['acceptance-derived-blocked', 'middle-item', 'actual-cause'],
        message: 'Dependency actual-cause requires intervention in Blocked.'
      },
      eligible: false
    };
    queuedBehindBlocker.dependency_blockers = [queuedBehindBlocker.dependency_blocker];
    const waitingEvidence = {
      ...waitingEvidenceSeed,
      item_id: waitingItem.item_id,
      provider: { ...(waitingEvidenceSeed.provider || {}), stored_state: 'Waiting', effective_state: 'Waiting' },
      activity: { state: 'Waiting' },
      dependency_context: {
        reason: waitingItem.dependency_reason,
        next_action: waitingItem.dependency_next_action,
        blockers: [],
        diagnostics: [],
        evidence_refs: [`provider:${waitingItem.item_id}`]
      }
    };
    const blockedEvidence = {
      ...waitingEvidenceSeed,
      item_id: queuedBehindBlocker.item_id,
      provider: { ...(waitingEvidenceSeed.provider || {}), stored_state: 'Ready', effective_state: 'Waiting' },
      activity: { state: 'Waiting' },
      dependency_context: {
        reason: queuedBehindBlocker.dependency_reason,
        next_action: queuedBehindBlocker.dependency_next_action,
        blockers: queuedBehindBlocker.dependency_blockers,
        diagnostics: [],
        evidence_refs: [`provider:${queuedBehindBlocker.item_id}`]
      }
    };
    waitingData.items = [waitingItem, queuedBehindBlocker];
    waitingData.transparency.items = [waitingEvidence, blockedEvidence];
    await page.unroute(url => url.pathname === '/api/snapshot');
    await page.route(url => url.pathname === '/api/snapshot', route => route.fulfill({ json: waitingData }));
    await page.reload({ waitUntil: 'domcontentloaded' });
    await waitForItems(page);
    assert.equal(await page.getByRole('button', { name: 'Filter work items: Queued', exact: true }).count(), 1, 'Waiting has an independent count');
    await selectStatus(page, 'Queued');
    assert.equal(await page.locator('#items .item-row').count(), 2, 'Queued includes dependents of blocked prerequisites');
    await page.locator('#items .item-row').filter({hasText: waitingItem.title}).click();
    await page.locator('#detail').getByText(waitingItem.dependency_reason, { exact: true }).waitFor();
    let waitingDetail = await page.locator('#detail').innerText();
    assert(waitingDetail.includes('Dependency status'));
    assert(waitingDetail.includes(waitingItem.dependency_reason));
    assert(waitingDetail.includes(waitingItem.dependency_next_action));
    assert(!waitingDetail.includes('Attempts and limits'), 'Waiting does not display retry accounting');
    await refresh(page);
    waitingDetail = await page.locator('#detail').innerText();
    assert(waitingDetail.includes(waitingItem.dependency_reason), 'Waiting detail survives refresh');
    await page.getByRole('searchbox', { name: 'Search work items' }).fill('');
    await page.getByRole('searchbox', { name: 'Search work items' }).fill(queuedBehindBlocker.item_id);
    await page.locator('#detail').getByText(queuedBehindBlocker.dependency_reason, { exact: true }).waitFor();
    const blockedDetail = await page.locator('#detail').innerText();
    assert(blockedDetail.includes('Actual cause'));
    assert(blockedDetail.includes('actual-cause'));
    assert(blockedDetail.includes('backlog/blocked/actual-cause.md'));
    assert(blockedDetail.includes('acceptance-derived-blocked → middle-item → actual-cause'));
    assert.equal(await page.getByRole('button', { name: /Retry blocked item/i }).count(), 0, 'Derived Blocked cannot expose an owned-item retry');
    console.log('PASS Waiting lifecycle: filter, count, dependency detail, refresh, causal ancestor, no retry');

    // An independent page proves the shell is usable before the expensive snapshot arrives.
    const loadingPage = await context.newPage();
    loadingPage.on('pageerror', error => errors.push(error.message));
    let releaseSnapshot;
    const snapshotGate = new Promise(resolve => { releaseSnapshot = resolve; });
    let failSnapshot = false;
    await loadingPage.route(url => url.pathname === '/api/snapshot', async route => {
      await snapshotGate;
      await route.fulfill(failSnapshot ? { status: 503, json: { error: 'Acceptance source temporarily unavailable' } } : { json: frozen });
    });
    await loadingPage.route('**/api/live', route => route.fulfill({ json: frozen.runtime }));
    await loadingPage.route('**/api/live/events', route => route.abort());
    await loadingPage.goto(target, { waitUntil: 'domcontentloaded' });
    await loadingPage.getByRole('heading', { name: 'Backlog', exact: true }).waitFor({ timeout: 3000 });
    assert.equal(await loadingPage.locator('#items .item-row').count(), 0, 'Delayed snapshot has not arrived yet');
    releaseSnapshot();
    await waitForItems(loadingPage);
    const retainedTitle = await loadingPage.locator('#detail h2').first().innerText();
    failSnapshot = true;
    await refresh(loadingPage);
    assert.equal(await loadingPage.locator('#detail h2').first().innerText(), retainedTitle, 'Failed refresh retains previously loaded detail');
    assert(await loadingPage.getByRole('alert').isVisible(), 'Failed refresh explains the current data problem');
    await loadingPage.close();
    console.log('PASS loading boundaries: shell before snapshot, retained data and error after failed refresh');

    // Controlled decision fixture retains real source/evidence shape while replacing every action binding.
    await page.setViewportSize({ width: 1440, height: 1000 });
    const seed = real.items.find(item => item.stored_state === 'User Action Required') || real.items[0];
    const seedEvidence = real.transparency.items.find(item => item.item_id === seed.item_id);
    assert(seedEvidence, 'Real source detail is available');
    const data = structuredClone(real);
    const item = { ...structuredClone(seed), title: 'Acceptance decision fixture', stored_state: 'User Action Required', effective_state: 'User Action Required', resumption: null };
    const detail = structuredClone(seedEvidence);
    const question = 'Which implementation should proceed?';
    const options = ['A — Keep the current contract', 'B — Extend the requirements'];
    detail.user_action = { question, options, resolved: false, resolution: 'Pending one complete option selection.', evidence_refs: [] };
    const companion = { ...structuredClone(item), item_id: 'acceptance-companion', title: 'Other item while a decision saves', stored_state: 'Ready', effective_state: 'Ready', eligible: true };
    data.items = [item, companion]; data.runtime = { available: false, agents: [], outcomes: {} };
    data.transparency.items = [detail];
    data.decisions = { enabled: true, csrf: 'acceptance-csrf', bindings: { [item.item_id]: { token: 'acceptance-binding', revision: item.revision, question } }, jobs: [] };
    let outcome = { job: 'acceptance-job', item_id: item.item_id, status: 'applied', persisted: true, state: 'Ready', detail: 'Saved the exact selected answer' };
    const submissions = [];
    let droppedOperation = null;
    let loseNextResponse = false;
    let dropNextPost = false;
    let lastSubmissionId;
    const submissionReceipts = new Map();
    await page.route('**/api/item-submissions/*', route => {
      const receipt = submissionReceipts.get(new URL(route.request().url()).pathname.split('/').at(-1));
      return route.fulfill({ status: receipt ? 200 : 404, json: receipt || { error: 'Not yet acknowledged' } });
    });
    let polls = 0;
    await page.unroute(url => url.pathname === '/api/snapshot');
    await page.route(url => url.pathname === '/api/snapshot', route => route.fulfill({ json: data }));
    await page.route('**/api/decisions', async route => {
      assert.equal(route.request().headers()['x-decision-token'], 'acceptance-csrf');
      submissions.push(route.request().postDataJSON());
      if (loseNextResponse) {
        loseNextResponse = false;
        droppedOperation = route.request().headers()['x-submission-operation'];
        await route.abort('failed');
        return;
      }
      if (droppedOperation) {
        assert.equal(route.request().headers()['x-submission-operation'], droppedOperation);
        assert.deepEqual(submissions.at(-1), submissions.at(-2));
        droppedOperation = null;
      }
      lastSubmissionId = route.request().headers()['x-item-submission'];
      if (dropNextPost) { dropNextPost = false; await route.abort('failed'); return; }
      await route.fulfill({ status: 202, json: { job: 'acceptance-job', item_id: item.item_id, status: 'submitted', persisted: null, detail: 'Checking saved answer', request_identity: { binding: data.decisions.bindings[item.item_id].token, revision: item.revision, question: detail.user_action.question } } });
    });
    await page.route('**/api/decisions/acceptance-job', route => {
      polls++;
      const identity = { binding: data.decisions.bindings[item.item_id].token, revision: item.revision, question: detail.user_action.question };
      return route.fulfill({ json: polls <= 3 ? { job: 'acceptance-job', item_id: item.item_id, status: 'submitted', persisted: null, detail: 'Still recording the saved answer', request_identity: identity } : { ...outcome, request_identity: identity } });
    });
    const publishQuestion = (question, revision) => {
      detail.user_action.question = question;
      item.revision = revision;
      data.decisions.bindings[item.item_id] = { token: `${revision}-binding`, revision, question };
    };
    const restart = async () => { await page.reload({ waitUntil: 'domcontentloaded' }); await waitForItems(page); await selectStatus(page, 'User Action Required'); await page.locator('#items .item-row').filter({ hasText: item.title }).click(); };
    await restart();
    const panel = page.locator('#detail');
    await selectStatus(page, 'Ready');
    await page.locator('#items .item-row').filter({ hasText: companion.title }).click();
    await panel.getByRole('heading', { name: companion.title, exact: true }).waitFor();
    await selectStatus(page, 'User Action Required');
    await page.locator('#items .item-row').filter({ hasText: item.title }).click();
    await panel.getByRole('heading', { name: 'Decision needed', exact: true }).waitFor();
    assert.deepEqual(errors, [], 'Selecting a non-decision item then a decision item preserves valid component state');
    assert.equal(await panel.getByRole('radio', { name: 'Allow request', exact: true }).count(), 0, 'Alternative choices cannot be replaced with ambiguous Allow');
    const copy = panel.getByRole('button', { name: 'Copy question', exact: true });
    assert.equal((await copy.innerText()).trim(), '', 'Copy controls use an icon with no visible Copy label');
    assert(await copy.getAttribute('title'), 'Copy icon has a descriptive tooltip');
    const questionNode = panel.getByText(question, { exact: true }).first();
    await questionNode.evaluate(node => {
      const range = document.createRange(); range.selectNodeContents(node);
      const selection = window.getSelection(); selection.removeAllRanges(); selection.addRange(range);
    });
    await refresh(page);
    assert.equal(await page.evaluate(() => String(window.getSelection())), question, 'Refreshing data retains selected question text');
    assert(await questionNode.evaluate(node => node.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }))), 'Context menu is not cancelled by a row mouse handler');
    await page.evaluate(() => window.getSelection().removeAllRanges());
    const disclosure = panel.locator('details').first();
    if (await disclosure.count()) {
      await disclosure.locator(':scope > summary').click();
      await refresh(page);
      assert(await disclosure.evaluate(node => node.open), 'Detail disclosure remains open after a snapshot refresh');
    }
    await panel.getByRole('radio', { name: options[1], exact: true }).check();
    const firstPoll = page.waitForResponse(response => response.url().endsWith('/api/decisions/acceptance-job'));
    await panel.getByRole('button', { name: 'Submit decision', exact: true }).click();
    await page.locator('#items .item-row').filter({ hasText: companion.title }).click();
    await firstPoll;
    await page.locator('#items .item-row').filter({ hasText: item.title }).click();
    await panel.getByText('Decision recorded: Saved the exact selected answer', { exact: true }).waitFor({ timeout: 15000 });
    assert.deepEqual(submissions[0], { binding: 'acceptance-binding', kind: 'answer', answer: options[1] });
    assert(polls >= 4, 'At least three consecutive submitted results continue polling until terminal without a page reload');
    assert.equal(await panel.getByRole('button', { name: 'Submit decision', exact: true }).count(), 0, 'Confirmed result cannot be submitted twice');

    publishQuestion('Which implementation should proceed after scope review?', 'draft-revision');
    await restart();
    await panel.getByRole('radio', { name: /^Write an answer/ }).check();
    await panel.getByLabel('Your answer', { exact: true }).fill('Keep my exact draft while background data updates.');
    data.decisions.bindings[item.item_id].token = 'refreshed-binding';
    await refresh(page);
    assert.equal(await panel.getByLabel('Your answer', { exact: true }).inputValue(), 'Keep my exact draft while background data updates.');
    await panel.getByRole('button', { name: 'Submit decision', exact: true }).click();
    await panel.getByText('Decision recorded: Saved the exact selected answer', { exact: true }).waitFor({ timeout: 15000 });
    assert.equal(submissions[1].answer, 'Keep my exact draft while background data updates.');
    assert.equal(submissions[1].binding, 'refreshed-binding', 'Submission uses the latest observed binding after refresh');

    publishQuestion('Which implementation should proceed after scheduling review?', 'cancel-revision');
    await restart();
    await panel.getByRole('radio', { name: /^Cancel item/ }).check();
    page.once('dialog', dialog => dialog.dismiss());
    await panel.getByRole('button', { name: 'Submit decision', exact: true }).click();
    assert.equal(submissions.length, 2, 'Dismissing cancellation sends no decision');
    page.once('dialog', dialog => dialog.accept());
    await panel.getByRole('button', { name: 'Submit decision', exact: true }).click();
    await panel.getByText('Decision recorded: Saved the exact selected answer', { exact: true }).waitFor({ timeout: 15000 });
    assert.equal(submissions[2].kind, 'cancel');

    data.decisions.jobs = [{ job: 'acceptance-job', item_id: item.item_id, status: 'unknown', persisted: null, detail: 'Timed out; saved submission retained', request_identity: { binding: data.decisions.bindings[item.item_id].token, revision: item.revision, question: detail.user_action.question } }];
    outcome = { ...outcome, detail: 'Recovered exact saved answer' };
    await restart();
    await panel.getByRole('button', { name: 'Retry saved answer', exact: true }).click();
    await panel.getByText('Decision recorded: Recovered exact saved answer', { exact: true }).waitFor({ timeout: 15000 });
    assert.deepEqual(submissions[3], { retry_job: 'acceptance-job' }, 'Retry uses saved identity, not a newly reconstructed answer');

    data.decisions.jobs = [];
    detail.user_action = { question: 'Do you approve this bounded correction?', options: [], resolved: false, evidence_refs: [] };
    data.decisions.bindings[item.item_id].question = detail.user_action.question;
    outcome = { ...outcome, status: 'rejected', persisted: false, detail: 'Record changed; review the current question' };
    await restart();
    await panel.getByRole('radio', { name: 'Allow request', exact: true }).check();
    await panel.getByRole('button', { name: 'Submit decision', exact: true }).click();
    await panel.getByText('Decision not applied: Record changed; review the current question', { exact: true }).waitFor({ timeout: 15000 });
    assert.equal(submissions[4].kind, 'allow');
    assert(await panel.getByRole('button', { name: 'Submit decision', exact: true }).isVisible(), 'Rejected submission preserves an actionable form');
    detail.user_action.question = 'Do you approve the revised bounded correction?';
    data.decisions.bindings[item.item_id] = { token: 'revised-question-binding', revision: item.revision, question: detail.user_action.question };
    await refresh(page);
    assert(!(await panel.getByRole('radio', { name: 'Allow request', exact: true }).isChecked()), 'A changed question cannot inherit the previous choice');
    outcome = { ...outcome, status: 'applied', persisted: true, detail: 'Saved revised approval' };
    await panel.getByRole('radio', { name: 'Allow request', exact: true }).check();
    await panel.getByRole('button', { name: 'Submit decision', exact: true }).click();
    await panel.getByText('Decision recorded: Saved revised approval', { exact: true }).waitFor({ timeout: 15000 });
    assert.equal(submissions[5].binding, 'revised-question-binding', 'Revision rejection recovers through a refreshed question and binding');
    for (const identity of [
      { binding: 'earlier-question-binding', revision: item.revision, question: 'A different earlier question' },
      { binding: data.decisions.bindings[item.item_id].token, revision: 'obsolete-revision', question: detail.user_action.question },
      undefined
    ]) {
      data.decisions.jobs = [{ job: 'obsolete-unknown-job', item_id: item.item_id, status: 'unknown', persisted: null, detail: 'Old question timed out', ...(identity ? { request_identity: identity } : {}) }];
      await restart();
      assert(await panel.getByRole('radio', { name: 'Allow request', exact: true }).isVisible(), 'An unmatched or unbound receipt cannot suppress the current decision form');
      assert.equal(await panel.getByRole('button', { name: 'Retry saved answer', exact: true }).count(), 0, 'The new question cannot retry an unmatched submission');
      assert(!(await panel.innerText()).includes('Old question timed out'));
    }
    data.decisions.jobs = [];
    publishQuestion('Do you approve the final bounded correction?', 'replay-revision');
    await restart();
    loseNextResponse = true;
    outcome = { ...outcome, status: 'applied', persisted: true, detail: 'Recovered after lost response' };
    await panel.getByRole('radio', { name: 'Allow request', exact: true }).check();
    await panel.getByRole('button', { name: 'Submit decision', exact: true }).click();
    await panel.getByText(/Result unconfirmed:/).waitFor();
    assert.equal(await panel.getByRole('button', { name: 'Retry saved answer', exact: true }).count(), 0, 'Lost response has no fabricated job identity');
    const currentIdentity = { binding: data.decisions.bindings[item.item_id].token, revision: item.revision, question: detail.user_action.question };
    data.decisions.jobs = [{ job: 'acceptance-job', item_id: item.item_id, status: 'submitted', persisted: null, detail: 'Recovered persisted job after lost response', request_identity: currentIdentity }];
    outcome = { ...outcome, status: 'applied', persisted: true, detail: 'Recovered after lost response' };
    submissionReceipts.set(lastSubmissionId, { http_status: 202, result: data.decisions.jobs[0] });
    await refresh(page);
    await panel.getByText('Decision recorded: Recovered after lost response', { exact: true }).waitFor({ timeout: 15000 });
    assert.equal(droppedOperation, null, 'The browser resumed the exact lost operation');
    data.decisions.jobs = [
      { job: 'older-rejected-job', item_id: item.item_id, status: 'rejected', persisted: false, detail: 'An older rejection', request_identity: currentIdentity },
      { job: 'acceptance-job', item_id: item.item_id, status: 'unknown', persisted: null, detail: 'Latest saved submission timed out', request_identity: currentIdentity }
    ];
    await restart();
    await panel.getByRole('button', { name: 'Retry saved answer', exact: true }).waitFor();
    assert((await panel.innerText()).includes('Latest saved submission timed out'), 'Newest matching receipt supersedes an older rejection');
    await panel.getByRole('button', { name: 'Retry saved answer', exact: true }).click();
    await panel.getByText('Decision recorded: Recovered after lost response', { exact: true }).waitFor({ timeout: 15000 });
    assert.deepEqual(submissions.at(-1), { retry_job: 'acceptance-job' });
    // A historical receipt may record only part of the still-pending question.
    for (const status of ['applied', 'already_resolved']) {
      data.decisions.jobs = [{ job: 'partial-answer-job', item_id: item.item_id, status, persisted: true, state: 'User Action Required', revision: item.revision, detail: 'Permission recorded; confirmation remains pending.', request_identity: currentIdentity }];
      await restart();
      await panel.getByText('Answer recorded; follow-up needed: Permission recorded; confirmation remains pending.', { exact: true }).waitFor();
      await panel.getByRole('radio', { name: /^Write an answer/ }).check();
      await panel.getByLabel('Your answer', { exact: true }).fill('The preview opens; continue the authorized review.');
      await refresh(page);
      assert.equal(await panel.getByLabel('Your answer', { exact: true }).inputValue(), 'The preview opens; continue the authorized review.');
      assert(await panel.getByRole('button', { name: 'Submit decision', exact: true }).isEnabled(), 'A partial recorded answer must leave an actionable form');
    }
    outcome = { ...outcome, state: 'Ready', detail: 'Follow-up recorded' };
    data.decisions.jobs = [];
    await panel.getByRole('button', { name: 'Submit decision', exact: true }).click();
    await panel.getByText('Decision recorded: Follow-up recorded', { exact: true }).waitFor({ timeout: 15000 });
    assert.equal(submissions.at(-1).answer, 'The preview opens; continue the authorized review.');
    assert.equal(await panel.getByRole('button', { name: 'Submit decision', exact: true }).count(), 0, 'A complete answer still prevents duplicate submission');

    // Delivery actions use a distinct immutable bridge without changing the legacy decision path above.
    const deliveryData = structuredClone(real);
    const deliverySeed = structuredClone(real.items[0]);
    const activeDeliveryId = 'd'.repeat(64);
    const activeDelivery = {
      ...deliverySeed,
      item_id: 'acceptance-active-delivery',
      title: 'Delivered change awaiting acceptance',
      stored_state: 'Awaiting acceptance',
      effective_state: 'Awaiting acceptance',
      revision: 'active-delivery-revision',
      historical_delivery: false,
      delivery_satisfied: true,
      acceptance: {
        schema_version: 1,
        delivery_id: activeDeliveryId,
        source_commit: 'source-commit-1',
        main_commit: 'main-commit-1',
        delivered_at: '2026-11-14T18:30:00Z',
        state: 'pending',
        decision: null
      }
    };
    const acceptedDelivery = {
      ...deliverySeed,
      item_id: 'acceptance-accepted-delivery',
      title: 'Accepted archived delivery',
      stored_state: 'Accepted',
      effective_state: 'Accepted',
      revision: 'accepted-delivery-revision',
      historical_delivery: false,
      delivery_satisfied: true,
      acceptance: { ...activeDelivery.acceptance, delivery_id: 'delivery-cycle-accepted', state: 'accepted', decision: 'accept_delivery' }
    };
    const historicalDelivery = {
      ...deliverySeed,
      item_id: 'acceptance-historical-delivery',
      title: 'Historical completed delivery',
      stored_state: 'Completed',
      effective_state: 'Completed',
      revision: 'historical-delivery-revision',
      historical_delivery: true,
      delivery_satisfied: true,
      acceptance: null
    };
    const legacyDelivery = {
      ...deliverySeed,
      item_id: 'acceptance-legacy-delivery',
      title: 'Legacy active completed delivery',
      stored_state: 'Completed',
      effective_state: 'Completed',
      revision: 'legacy-delivery-revision',
      historical_delivery: false,
      delivery_satisfied: true,
      acceptance: null
    };
    const needsHelp = { ...deliverySeed, item_id: 'acceptance-needs-help', title: 'A real unresolved user decision', stored_state: 'User Action Required', effective_state: 'User Action Required', acceptance: null, historical_delivery: false };
    const blockedWork = { ...needsHelp, item_id: 'acceptance-blocked', title: 'Work blocked by a concrete problem', stored_state: 'Blocked', effective_state: 'Blocked' };
    deliveryData.items = [activeDelivery, acceptedDelivery, historicalDelivery, legacyDelivery, needsHelp, blockedWork];
    deliveryData.runtime = { available: false, agents: [], outcomes: {} };
    deliveryData.transparency.items = deliveryData.items.map(deliveryItem => ({ item_id: deliveryItem.item_id }));
    const deliveryBindings = {
      [activeDelivery.item_id]: { token: 'binding-active', revision: activeDelivery.revision, delivery_id: activeDeliveryId, state: 'Awaiting acceptance', actions: ['accept_delivery', 'request_changes', 'create_followup'] },
      [acceptedDelivery.item_id]: { token: 'binding-accepted', revision: acceptedDelivery.revision, delivery_id: 'delivery-cycle-accepted', state: 'Accepted', actions: ['create_followup'] },
      [historicalDelivery.item_id]: { token: 'binding-historical', revision: historicalDelivery.revision, delivery_id: null, state: 'Completed', actions: ['create_followup'] },
      [legacyDelivery.item_id]: { token: 'binding-legacy', revision: legacyDelivery.revision, delivery_id: null, state: 'Completed', actions: ['create_followup'] }
    };
    deliveryData.delivery_actions = { enabled: true, csrf: 'delivery-csrf', bindings: deliveryBindings, jobs: [] };
    const deliverySubmissions = [];
    let deliveryJobSequence = 0;
    let deliveryResponseStatus = 202;
    let deliveryResultStatus = 'submitted';
    let deliveryResultResolution = 'none';
    let deliveryResultDetail = 'Delivery action saved';
    let deliveryCreatedItem = null;
    let deliveryOmitCreatedItem = false;
    let holdDeliveryResponse = null;
    let deliveryResponsesToLose = 0;
    let deliveryError = null;
    let deliverySnapshotFailure = null;
    const deliveryJobs = new Map();
    const browserOperations = new Map();
    const deliveryIdentity = (job, request, itemId) => {
      const result = {
        job,
        item_id: itemId,
        decision_id: `decision-${job}`,
        status: deliveryResultStatus,
        persisted: deliveryResultStatus === 'submitted' ? null : deliveryResultStatus === 'unknown' ? null : deliveryResultStatus === 'rejected' ? false : true,
        resolution: deliveryResultResolution,
        state: deliveryResultResolution === 'accepted' ? 'Completed' : deliveryResultResolution === 'changes_requested' ? 'Ready' : 'Completed',
        revision: request?.binding ? deliveryBindings[itemId]?.revision : null,
        workspace: 'test-workspace',
        locator: `backlog/${itemId}.md`,
        detail: deliveryResultDetail,
        protocol: 'delivery-actions-v1',
        operation_id: deliveryJobs.get(job)?.operation ?? `operation-${job}`,
        created_item: deliveryCreatedItem
      };
      if (deliveryOmitCreatedItem) delete result.created_item;
      return result;
    };
    await page.unroute(url => url.pathname === '/api/snapshot');
    await page.route(url => url.pathname === '/api/snapshot', async route => {
      const failure = deliverySnapshotFailure;
      deliverySnapshotFailure = null;
      if (failure === 'http') { await route.fulfill({ status: 503, json: { error: 'Follow-up snapshot is temporarily unavailable' } }); return; }
      if (failure === 'network') { await route.abort('failed'); return; }
      if (failure === 'stall') {
        await new Promise(resolve => setTimeout(resolve, 20000));
        try { await route.fulfill({ json: deliveryData }); } catch { /* The bounded browser request already cancelled this route. */ }
        return;
      }
      await route.fulfill({ json: deliveryData });
    });
    await page.unroute('**/api/delivery-actions');
    await page.route('**/api/delivery-actions', async route => {
      assert.equal(route.request().headers()['x-delivery-action-token'], 'delivery-csrf');
      const request = route.request().postDataJSON();
      deliverySubmissions.push(request);
      lastSubmissionId = route.request().headers()['x-item-submission'];
      if (request.retry_job) {
        const saved = deliveryJobs.get(request.retry_job);
        assert(saved, 'Exact retry references a server-issued saved job');
        await route.fulfill({ status: deliveryResponseStatus, json: deliveryIdentity(request.retry_job, saved.request, saved.itemId) });
        return;
      }
      const itemId = Object.keys(deliveryBindings).find(candidate => deliveryBindings[candidate].token === request.binding);
      assert(itemId, 'Submission uses a server-issued binding');
      const operation = route.request().headers()['x-submission-operation'];
      assert.match(operation, /^[a-f0-9]{32}$/);
      let job = browserOperations.get(operation);
      if (job) {
        assert.deepEqual(request, deliveryJobs.get(job).request, 'A replay retains the exact request for its browser operation');
      } else {
        job = `delivery-job-${++deliveryJobSequence}`;
        browserOperations.set(operation, job);
        deliveryJobs.set(job, { request, itemId, operation });
      }
      if (holdDeliveryResponse) await holdDeliveryResponse;
      if (deliveryResponsesToLose > 0) { deliveryResponsesToLose--; await route.abort('failed'); return; }
      if (deliveryResponseStatus >= 400) { await route.fulfill({ status: deliveryResponseStatus, json: { error: deliveryError || 'Delivery action rejected' } }); return; }
      await route.fulfill({ status: deliveryResponseStatus, json: deliveryIdentity(job, request, itemId) });
    });
    await page.route('**/api/delivery-actions/*', route => {
      const job = new URL(route.request().url()).pathname.split('/').at(-1);
      const saved = deliveryJobs.get(job);
      assert(saved, 'Polling uses the exact saved delivery job');
      return route.fulfill({ json: deliveryIdentity(job, saved.request, saved.itemId) });
    });
    const openDelivery = async (deliveryItem) => {
      await selectStatus(page, deliveryItem === activeDelivery ? 'Awaiting acceptance' : 'Completed');
      await page.getByRole('searchbox', { name: 'Search work items' }).fill(deliveryItem.item_id);
      await page.locator('#items .item-row').first().click();
      await panel.getByRole('heading', { name: deliveryItem.title, exact: true }).waitFor();
    };
    await page.reload({ waitUntil: 'domcontentloaded' });
    await waitForItems(page);
    await selectStatus(page, 'Completed');
    assert.equal(await page.locator('#items .item-row').count(), 3, 'Completed count agrees with its list');
    await panel.locator('.detail-tags').getByText('Completed', { exact: true }).waitFor();
    assert((await panel.innerText()).includes('Completed'), 'Completed detail agrees with the selected list');
    for (const [state, id] of [['Awaiting acceptance', activeDelivery.item_id], ['Needs action', needsHelp.item_id], ['Blocked', blockedWork.item_id]]) {
      await page.getByRole('button', { name: `Filter work items: ${state}`, exact: true }).click();
      assert.equal(await page.locator('#items .item-row').count(), 1, `${state} has its own count and list`);
      assert.equal(await page.locator('#items .item-row').getAttribute('data-item-id'), id);
      await selectStatus(page, state);
      assert.equal(await page.locator('#items .item-row').getAttribute('data-item-id'), id);
    }
    // Unavailable actions and stale execution evidence must never turn saved deliveries into trouble.
    deliveryData.delivery_actions = { enabled: false, bindings: {}, jobs: [] };
    deliveryData.runtime.outcomes = Object.fromEntries([activeDelivery, acceptedDelivery, historicalDelivery, legacyDelivery].map(item => [item.item_id, {status: 'user_action_required', time: 9999999999}]));
    await refresh(page);
    await page.getByRole('button', { name: 'Filter work items: Awaiting acceptance', exact: true }).click();
    assert.equal(await page.locator('#items .item-row').getAttribute('data-item-id'), activeDelivery.item_id);
    await panel.locator('.detail-tags').getByText('Awaiting acceptance', {exact: true}).waitFor();
    assert.equal(await page.getByRole('button', {name: 'Filter work items: Needs action', exact: true}).count(), 1);
    assert.equal(await page.getByRole('button', {name: 'Filter work items: Accepted', exact: true}).count(), 0);
    assert.equal(await page.getByRole('button', {name: 'Filter work items: Completed', exact: true}).count(), 1);
    await page.getByRole('button', {name: 'Filter work items: Completed', exact: true}).click();
    assert.equal(await page.locator('#items .item-row').count(), 3);
    await panel.locator('.detail-tags').getByText('Completed', {exact: true}).waitFor();
    await page.getByRole('button', {name: 'Filter work items: Awaiting acceptance', exact: true}).click();
    await assertNarrow(page);
    if (evidenceDir) { await fs.mkdir(evidenceDir, {recursive:true}); await page.screenshot({path:path.join(evidenceDir, 'acceptance-status-narrow.png'), fullPage:true}); }
    await page.setViewportSize({width:1440,height:1000});
    if (evidenceDir) await page.screenshot({path:path.join(evidenceDir, 'acceptance-status-desktop.png'), fullPage:true});
    deliveryData.delivery_actions = { enabled: true, csrf: 'delivery-csrf', bindings: deliveryBindings, jobs: [] };
    deliveryData.runtime.outcomes = {};
    await refresh(page);
    await page.getByRole('searchbox', { name: 'Search work items' }).fill('');
    await page.getByRole('button', {name: 'Filter work items: Awaiting acceptance', exact: true}).click();
    assert.equal(await page.locator('#items .item-row').count(), 1);
    await panel.locator('.detail-tags').getByText('Awaiting acceptance', {exact: true}).waitFor();
    await page.getByRole('searchbox', { name: 'Search work items' }).fill('');
    await openDelivery(activeDelivery);
    await panel.getByRole('heading', { name: 'Acceptance required', exact: true }).waitFor();
    for (const actionName of ['Accept delivery', 'Request changes', 'Create follow-up']) {
      assert.equal(await panel.getByRole('button', { name: actionName, exact: true }).count(), 1, `Active delivery offers ${actionName}`);
    }
    assert(!(await panel.innerText()).includes(activeDeliveryId), 'The full delivery ID does not lead the action panel');
    await panel.getByText('Delivery evidence', { exact: true }).click();
    const deliveryCopy = panel.getByRole('button', { name: 'Copy delivery ID', exact: true });
    assert.equal((await deliveryCopy.innerText()).trim(), '', 'Delivery copy control is icon-only');
    assert.equal(await deliveryCopy.getAttribute('title'), 'Copy delivery ID', 'Delivery copy control has a descriptive tooltip');

    deliveryResponseStatus = 400;
    deliveryError = 'Acceptance request is invalid';
    await panel.getByRole('button', { name: 'Accept delivery', exact: true }).click();
    await panel.getByText(/Acceptance request is invalid/).waitFor();
    assert.deepEqual(deliverySubmissions.at(-1), { binding: 'binding-active', kind: 'accept_delivery', payload: {} });

    await panel.getByRole('button', { name: 'Request changes', exact: true }).click();
    assert.equal(await panel.getByRole('button', {name:'Accept delivery', exact:true}).count(), 0);
    const previousSubmissions = deliverySubmissions.length;
    await panel.getByRole('button', { name: 'Cancel', exact: true }).click();
    assert.equal(deliverySubmissions.length, previousSubmissions);
    await panel.getByRole('button', { name: 'Request changes', exact: true }).click();
    await panel.getByText('Sending this feedback saves it for another round of work. Work can resume once its prerequisites are complete.').waitFor();
    await panel.getByRole('button', { name: 'Send feedback', exact: true }).click();
    assert(await panel.getByText('Explain the requested changes first.', { exact: true }).isVisible());
    await panel.getByLabel('What needs to change?', { exact: true }).fill('Keep this exact correction draft.');
    deliveryResponseStatus = 409;
    deliveryError = 'Source record is missing or ambiguous';
    await panel.getByRole('button', { name: 'Send feedback', exact: true }).click();
    await panel.getByText(/not applied/i).waitFor();
    assert.equal(await panel.getByLabel('What needs to change?', { exact: true }).inputValue(), 'Keep this exact correction draft.', '409 preserves the change draft');
    assert.deepEqual(deliverySubmissions.at(-1), { binding: 'binding-active', kind: 'request_changes', payload: { requested_changes: 'Keep this exact correction draft.' } });
    deliveryResponseStatus = 202;
    deliveryError = null;
    deliveryResponsesToLose = 2;
    const jobsBeforeLostResponse = deliveryJobs.size;
    const postsBeforeLostResponse = deliverySubmissions.length;
    await panel.getByRole('button', { name: 'Send feedback', exact: true }).click();
    await panel.getByText(/We couldn’t confirm your request/).waitFor();
    assert(!(await panel.innerText()).includes('Delivery action not applied'), 'An unknown response never claims that the action was not applied');
    assert.equal(await panel.getByRole('group', { name: 'Delivery actions' }).count(), 0, 'An uncertain new submission hides every new-intent control');
    assert.equal(await panel.getByRole('button', { name: 'Check request status', exact: true }).count(), 1, 'An uncertain new submission offers reconciliation only');
    const lostResponseJob = [...deliveryJobs.keys()].at(-1);
    deliveryResultStatus = 'applied';
    deliveryResultResolution = 'changes_requested';
    deliveryResultDetail = 'Changes requested on the delivered item';
    deliveryData.delivery_actions.jobs = [{
      ...deliveryIdentity(lostResponseJob, deliveryJobs.get(lostResponseJob).request, activeDelivery.item_id),
      status: 'submitted', persisted: null, resolution: 'none', detail: 'Recovered the saved operation after the response was lost'
    }];
    submissionReceipts.set(lastSubmissionId, { http_status: 202, result: deliveryData.delivery_actions.jobs[0] });
    await panel.getByRole('button', { name: 'Check request status', exact: true }).click();
    await panel.getByText('Changes requested on the delivered item', { exact: true }).waitFor();
    assert.equal(deliverySubmissions.length, postsBeforeLostResponse + 2, 'A lost response replays once, then recovers via snapshot and polling');
    assert.equal(deliveryJobs.size, jobsBeforeLostResponse + 1, 'The two POSTs save one operation');
    await panel.getByRole('button', { name: 'Request changes', exact: true }).click();
    assert.equal(await panel.getByLabel('What needs to change?', { exact: true }).inputValue(), 'Keep this exact correction draft.', 'Reconciliation preserves the exact change draft');
    deliveryData.delivery_actions.jobs = [];

    // Reload the unchanged fixture for a fresh intentional follow-up.
    deliveryResultStatus = 'submitted';
    deliveryResultResolution = 'none';
    deliveryResultDetail = 'Follow-up request saved';
    deliveryResponseStatus = 202;
    await page.reload({ waitUntil: 'domcontentloaded' });
    await waitForItems(page);
    await openDelivery(activeDelivery);
    await panel.getByRole('button', { name: 'Create follow-up', exact: true }).click();
    await panel.getByRole('button', { name: 'Create Ready follow-up', exact: true }).click();
    assert(await panel.getByText('Enter a title and requested work first.', { exact: true }).isVisible());
    await panel.getByLabel('Follow-up title', { exact: true }).fill('Follow up on delivered behavior');
    await panel.getByLabel('Work type', { exact: true }).selectOption('Investigation');
    await panel.getByLabel('Requested work', { exact: true }).fill('Investigate the remaining edge case.');
    assert.equal(await panel.getByLabel(/depend/i).count(), 0, 'Follow-up form exposes no dependency input');
    let releaseDeliveryResponse;
    holdDeliveryResponse = new Promise(resolve => { releaseDeliveryResponse = resolve; });
    const firstSubmit = panel.getByRole('button', { name: 'Create Ready follow-up', exact: true });
    await firstSubmit.click();
    assert(await firstSubmit.isDisabled(), 'Submission locks immediately to prevent duplicate effects');
    await firstSubmit.click({ force: true });
    releaseDeliveryResponse();
    holdDeliveryResponse = null;
    await panel.getByText(/Processing delivery action/i).waitFor();
    await panel.getByText('Saved operation', { exact: true }).click();
    const operationCopy = panel.getByRole('button', { name: 'Copy saved operation ID', exact: true });
    assert.equal((await operationCopy.innerText()).trim(), '', 'Saved-operation copy control is icon-only');
    assert.equal(await operationCopy.getAttribute('title'), 'Copy saved operation ID', 'Saved-operation copy control has a descriptive tooltip');
    assert.equal(deliverySubmissions.filter(request => request.kind === 'create_followup').length, 1, 'Duplicate clicks create one intentional operation');
    const submittedJob = [...deliveryJobs.keys()].at(-1);
    deliveryData.delivery_actions.jobs = [{ ...deliveryIdentity(submittedJob, deliveryJobs.get(submittedJob).request, activeDelivery.item_id), status: 'unknown', persisted: null, resolution: 'none', detail: 'Traceback: ModuleNotFoundError: jsonschema' }];
    await refresh(page);
    await panel.getByRole('button', { name: 'Retry request', exact: true }).waitFor();
    assert.equal(await panel.getByRole('button',{name:'Check request status',exact:true}).count(),0);
    assert(!(await panel.innerText()).includes('Traceback'));
    deliveryResultStatus = 'applied';
    deliveryResultResolution = 'followup_created';
    deliveryResultDetail = 'Created the Ready follow-up';
    deliveryCreatedItem = { item_id: 'created-follow-up', revision: 'created-revision', locator: 'backlog/feature-backlog/created-follow-up.md' };
    await panel.getByRole('button', { name: 'Retry request', exact: true }).click();
    const createdLink = panel.getByRole('button', { name: 'Open follow-up created-follow-up', exact: true });
    await createdLink.waitFor();
    assert.deepEqual(deliverySubmissions.at(-1), { retry_job: submittedJob }, 'Recovery retries the exact server-issued job without reconstructing payload');
    await page.evaluate(() => {
      window.__acceptanceNavigationCount = 0;
      const original = HTMLElement.prototype.scrollIntoView;
      HTMLElement.prototype.scrollIntoView = function (...args) {
        if (this.id === 'view-work') window.__acceptanceNavigationCount++;
        return original.apply(this, args);
      };
    });
    // The persisted receipt can arrive before the next snapshot contains its new child.
    await createdLink.click();
    const retryCreatedLink = panel.getByRole('button', { name: 'Retry opening follow-up created-follow-up', exact: true });
    await retryCreatedLink.waitFor();
    assert(await panel.getByRole('status').filter({ hasText: 'not in the latest backlog snapshot' }).isVisible(), 'A successful refresh without the child explains that another refresh is needed');
    assert(await retryCreatedLink.isEnabled(), 'A successful refresh without the child re-enables an explicit retry');
    assert.equal(await page.evaluate(() => window.__acceptanceNavigationCount), 0, 'A missing child does not navigate to a stale selection');
    deliveryData.items.push({ ...deliverySeed, item_id: 'created-follow-up', title: 'Follow up on delivered behavior', stored_state: 'Ready', effective_state: 'Ready', revision: 'created-revision', originating_work_item: { item_id: activeDelivery.item_id } });
    deliveryData.transparency.items.push({ item_id: 'created-follow-up' });
    await retryCreatedLink.click();
    await panel.getByRole('heading', { name: 'Follow up on delivered behavior', exact: true }).waitFor();
    await panel.getByRole('heading', { name: 'Originating work item', exact: true }).waitFor();
    assert.equal(await page.evaluate(() => window.__acceptanceNavigationCount), 1, 'The child appears after a later refresh and navigates exactly once');
    assert((await panel.innerText()).includes('it is not a dependency'), 'Created follow-up explains context-only origin');
    await panel.getByRole('button', { name: activeDelivery.title, exact: true }).click();
    await panel.getByRole('heading', { name: activeDelivery.title, exact: true }).waitFor();
    const postsBeforeNavigationFailures = deliverySubmissions.length;
    const navigationCountBeforeFailures = await page.evaluate(() => window.__acceptanceNavigationCount);
    deliverySnapshotFailure = 'http';
    await panel.getByRole('button', { name: 'Open follow-up created-follow-up', exact: true }).click();
    await panel.getByRole('alert').filter({ hasText: 'Follow-up snapshot is temporarily unavailable' }).waitFor();
    const retryAfterHttpFailure = panel.getByRole('button', { name: 'Retry opening follow-up created-follow-up', exact: true });
    assert(await retryAfterHttpFailure.isEnabled(), 'HTTP failure releases the in-flight guard and enables Retry');
    deliverySnapshotFailure = 'network';
    await retryAfterHttpFailure.click();
    await panel.getByRole('alert').filter({ hasText: /could not refresh/i }).waitFor();
    assert(await retryAfterHttpFailure.isEnabled(), 'Network failure leaves the pending target retryable');
    deliverySnapshotFailure = 'stall';
    await retryAfterHttpFailure.click();
    await panel.getByRole('alert').filter({ hasText: /timed out/i }).waitFor({ timeout: 20000 });
    assert(await retryAfterHttpFailure.isEnabled(), 'A stalled refresh is cancelled within its bound and enables Retry');
    await retryAfterHttpFailure.click();
    await panel.getByRole('heading', { name: 'Follow up on delivered behavior', exact: true }).waitFor();
    assert.equal(await page.evaluate(() => window.__acceptanceNavigationCount), navigationCountBeforeFailures + 1, 'Retries navigate to the pending child exactly once');
    assert.equal(deliverySubmissions.length, postsBeforeNavigationFailures, 'Navigation retries never duplicate the delivery operation');
    await panel.getByRole('button', { name: activeDelivery.title, exact: true }).click();
    await panel.getByRole('heading', { name: activeDelivery.title, exact: true }).waitFor();
    deliveryResponseStatus = 400;
    deliveryError = 'Fixture stops the second intentional follow-up';
    await panel.getByRole('button', { name: 'Create follow-up', exact: true }).click();
    await panel.getByRole('button', { name: 'Create Ready follow-up', exact: true }).click();
    await panel.getByText(/second intentional follow-up/).waitFor();
    assert.equal(deliverySubmissions.at(-1).kind, 'create_followup', 'A later intentional follow-up is a new full submission');
    assert.equal(Object.hasOwn(deliverySubmissions.at(-1), 'operation_id'), false, 'The browser sends the new operation ID in the header');
    assert.notEqual([...deliveryJobs.keys()].at(-1), submittedJob, 'The bridge assigns a distinct job to the later intentional follow-up');
    deliveryResponseStatus = 202;
    deliveryError = null;
    deliveryResultStatus = 'applied';
    deliveryResultResolution = 'followup_created';
    deliveryResultDetail = 'Recovered orphaned submitted operation';
    deliveryData.delivery_actions.jobs = [{ ...deliveryIdentity(submittedJob, deliveryJobs.get(submittedJob).request, activeDelivery.item_id), status: 'submitted', persisted: null, resolution: 'none', detail: 'Saved operation was submitted before reload', created_item: null }];
    const postsBeforeOrphanRecovery = deliverySubmissions.length;
    await page.reload({ waitUntil: 'domcontentloaded' });
    await waitForItems(page);
    await openDelivery(activeDelivery);
    await panel.getByText('Recovered orphaned submitted operation', { exact: true }).waitFor({ timeout: 15000 });
    assert.equal(deliverySubmissions.length, postsBeforeOrphanRecovery, 'Reload polls the saved submitted job without creating a fresh intent');

    deliveryData.delivery_actions.jobs = [];
    deliveryResultStatus = 'applied';
    deliveryResultResolution = 'followup_created';
    deliveryResultDetail = 'Malformed follow-up result';
    deliveryCreatedItem = null;
    await openDelivery(acceptedDelivery);
    await panel.getByRole('button', { name: 'Create follow-up', exact: true }).click();
    await panel.getByLabel('Follow-up title', { exact: true }).fill('Null created item result');
    await panel.getByLabel('Requested work', { exact: true }).fill('Reject a persisted follow-up result without its created item.');
    await panel.getByRole('button', { name: 'Create Ready follow-up', exact: true }).click();
    await panel.getByText(/We couldn’t confirm your request/).waitFor();
    assert.equal(await panel.getByRole('button', { name: /Open follow-up/ }).count(), 0, 'A null created_item cannot render persisted follow-up success');
    assert.equal(await panel.getByRole('button', { name: 'Check request status', exact: true }).count(), 1, 'A malformed result enters reconciliation instead of enabling a new intent');
    const malformedAcceptedSubmission = lastSubmissionId;

    await page.reload({ waitUntil: 'domcontentloaded' });
    await waitForItems(page);
    deliveryOmitCreatedItem = true;
    await openDelivery(historicalDelivery);
    await panel.getByRole('button', { name: 'Create follow-up', exact: true }).click();
    await panel.getByLabel('Follow-up title', { exact: true }).fill('Missing created item result');
    await panel.getByLabel('Requested work', { exact: true }).fill('Reject a persisted follow-up result that omits its created item.');
    await panel.getByRole('button', { name: 'Create Ready follow-up', exact: true }).click();
    await panel.getByText(/We couldn’t confirm your request/).waitFor();
    assert.equal(await panel.getByRole('button', { name: /Open follow-up/ }).count(), 0, 'A missing created_item cannot render persisted follow-up success');
    deliveryOmitCreatedItem = false;
    // Reload must retain an unconfirmed mutation. Finish these controlled failure
    // scenarios through exact receipts before testing ordinary action eligibility.
    submissionReceipts.set(lastSubmissionId, { http_status: 400, result: { error: 'Fixture reconciled malformed reply as rejected' } });
    submissionReceipts.set(malformedAcceptedSubmission, { http_status: 400, result: { error: 'Fixture reconciled malformed reply as rejected' } });
    await panel.getByText('Fixture reconciled malformed reply as rejected', { exact: true }).waitFor();
    await openDelivery(acceptedDelivery);
    await panel.getByText('Fixture reconciled malformed reply as rejected', { exact: true }).waitFor();

    await page.reload({ waitUntil: 'domcontentloaded' });
    await waitForItems(page);

    for (const [deliveryItem, allowedActions] of [
      [acceptedDelivery, ['Create follow-up']],
      [historicalDelivery, ['Create follow-up']],
      [legacyDelivery, ['Create follow-up']]
    ]) {
      await openDelivery(deliveryItem);
      for (const actionName of ['Accept delivery', 'Request changes', 'Create follow-up']) {
        assert.equal(await panel.getByRole('button', { name: actionName, exact: true }).count(), allowedActions.includes(actionName) ? 1 : 0, `${deliveryItem.item_id} action eligibility`);
      }
    }
    await openDelivery(historicalDelivery);
    assert((await panel.innerText()).includes('Create a follow-up to track additional work on this item.'), 'Historical delivery copy explains the available action without repeating archival detail');
    deliveryResponseStatus = 400;
    deliveryError = 'Fixture stops before provider mutation';
    for (const deliveryItem of [acceptedDelivery, historicalDelivery]) {
      await openDelivery(deliveryItem);
      await panel.getByRole('button', { name: 'Create follow-up', exact: true }).click();
      await panel.getByLabel('Follow-up title', { exact: true }).fill(`Follow up from ${deliveryItem.item_id}`);
      await panel.getByLabel('Requested work', { exact: true }).fill('Preserve the source as context only.');
      await panel.getByRole('button', { name: 'Create Ready follow-up', exact: true }).click();
      await panel.getByText(/Fixture stops before provider mutation/).waitFor();
      assert.equal(deliverySubmissions.at(-1).binding, deliveryBindings[deliveryItem.item_id].token, `${deliveryItem.item_id} uses its own stable source binding`);
      assert.equal(deliverySubmissions.at(-1).payload.requested_work, 'Preserve the source as context only.');
    }
    deliveryResponseStatus = 202;
    deliveryError = null;
    await openDelivery(legacyDelivery);
    assert((await panel.innerText()).includes('Dev Backlog Steward'), 'Legacy active Completed identifies the reconciliation owner');
    assert.equal(await panel.getByRole('button', { name: 'Check request status', exact: true }).count(), 0, 'Legacy active Completed has no pending request');
    deliveryData.delivery_actions.enabled = false;
    deliveryData.delivery_actions.reason = 'The local delivery-action runner needs updating or restarting.';
    await refresh(page);
    await openDelivery(activeDelivery);
    assert.equal(await panel.getByRole('button', { name: 'Accept delivery', exact: true }).count(), 0, 'Unavailable runner cannot expose a working-looking Accept action');
    assert((await panel.innerText()).includes('needs updating or restarting'), 'Unavailable runner names the runtime-owner recovery');
    assert.equal(await panel.getByRole('button', { name: 'Refresh availability', exact: true }).count(), 1, 'Unavailable runner offers Refresh');
    deliveryData.delivery_actions.enabled = true;
    delete deliveryData.delivery_actions.reason;
    await refresh(page);
    await openDelivery(legacyDelivery);
    await page.setViewportSize({ width: 390, height: 844 });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Delivery actions do not overflow the narrow viewport');
    await panel.getByRole('button', { name: 'Create follow-up', exact: true }).focus();
    assert.equal(await page.evaluate(() => document.activeElement?.textContent), 'Create follow-up', 'Delivery actions are keyboard focusable');
    assert.deepEqual(errors, [], 'Delivery workflow produces no browser runtime errors');
    console.log('PASS delivery acceptance: four record forms, validation, draft retention, exact retry, duplicate lock, origin navigation, accessibility, narrow layout');
    await assertNarrow(page);
    assert.deepEqual(errors, [], 'No browser runtime errors');
    console.log('PASS controlled decisions: exact option/custom answer/cancel/allow, automatic result polling, draft preservation, unknown saved-job retry, explicit rejection');
    if (evidenceDir) { await fs.mkdir(evidenceDir, { recursive: true }); await page.screenshot({ path: path.join(evidenceDir, 'react-acceptance-narrow.png'), fullPage: true }); }
  } catch (error) {
    if (evidenceDir && page) { await fs.mkdir(evidenceDir, { recursive: true }); await page.screenshot({ path: path.join(evidenceDir, 'react-acceptance-failure.png'), fullPage: true }); await fs.writeFile(path.join(evidenceDir, 'react-acceptance-failure.txt'), `${error.stack}\n${errors.join('\n')}`); }
    throw error;
  } finally {
    await context.tracing.stop(evidenceDir ? { path: path.join(evidenceDir, 'react-acceptance-trace.zip') } : {});
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });

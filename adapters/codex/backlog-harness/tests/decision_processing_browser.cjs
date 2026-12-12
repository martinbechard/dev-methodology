// Exercise a slow submission without sending a decision to the live backlog.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");

async function checkFeedback(browser, base, width) {
  const page = await browser.newPage({ viewport: {width, height: 900} });
  const data = await (await page.request.get(base + "/api/snapshot")).json();
  const item = data.items[0];
  const deliveryId = "d".repeat(64);
  data.items = [item];
  Object.assign(item, {
    stored_state: "Awaiting acceptance", effective_state: "Awaiting acceptance",
    historical_delivery: false, delivery_satisfied: true,
    acceptance: {schema_version: 1, delivery_id: deliveryId, state: "pending", decision: null,
      source_commit: "fixture-source", main_commit: "fixture-main", delivered_at: "2026-11-14T18:30:00Z"}
  });
  data.delivery_actions = {enabled: true, csrf: "fixture", jobs: [], bindings: {
    [item.item_id]: {token: "fixture", revision: item.revision, delivery_id: deliveryId,
      state: "Awaiting acceptance", actions: ["request_changes"]}
  }};
  const feedback = "  Keep the résumé intact.\n\nPreserve this line.  ";
  let original;
  let outcome;
  let retried = false;
  await page.route(url => url.pathname === '/api/snapshot', route => route.fulfill({json: data}));
  await page.route("**/api/delivery-actions/feedback", route => route.fulfill({json: outcome}));
  await page.route("**/api/delivery-actions", async route => {
    const request = route.request();
    const body = request.postDataJSON();
    if (body.retry_job) {
      assert.deepEqual(body, {retry_job: "feedback"});
      retried = true;
      outcome = {...outcome, status: "applied", persisted: true, resolution: "changes_requested",
        state: "Ready", detail: "Your feedback was saved."};
      data.delivery_actions.jobs = [outcome];
      return route.fulfill({json: outcome});
    }
    const operation = request.headers()["x-submission-operation"];
    assert.match(operation, /^[a-f0-9]{32}$/);
    assert.deepEqual(body, {binding: "fixture", kind: "request_changes", payload: {requested_changes: feedback}});
    const submission = {operation, body: request.postData()};
    if (!original) {
      original = submission;
      return route.fulfill({status: 503, json: {error: "Feedback storage is temporarily unavailable."}});
    }
    assert.deepEqual(submission, original);
    outcome = {job: "feedback", item_id: item.item_id, operation_id: operation,
      protocol: "delivery-actions-v1", revision: item.revision, status: "submitted",
      persisted: null, resolution: "none", created_item: null, detail: "Your feedback was queued."};
    data.delivery_actions.jobs = [outcome];
    return route.fulfill({status: 202, json: outcome});
  });
  await page.goto(base);
  await page.getByRole("button", {name: "Filter work items: Awaiting acceptance", exact: true}).click();
  await page.locator("#items .item-row").first().click();
  await page.getByRole("button", {name: "Request changes", exact: true}).click();
  await page.getByLabel("What needs to change?").fill(feedback);
  await page.getByRole("button", {name: "Send feedback", exact: true}).click();
  await page.getByRole("button", {name: "Retry same submission", exact: true}).click();
  await page.getByText("Processing delivery action: Your feedback was queued.", {exact: true}).waitFor();
  outcome = {...outcome, status: "unknown"};
  const retry = page.getByRole("button", {name: "Retry request", exact: true});
  await retry.scrollIntoViewIfNeeded();
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  if (process.env.SUBMISSION_SCREENSHOTS) {
    await page.screenshot({path: `${process.env.SUBMISSION_SCREENSHOTS}/feedback-failure-${width}.png`});
  }
  await retry.click();
  await page.getByText("Your feedback was saved.", {exact: true}).waitFor();
  assert(retried);
  await page.close();
  console.log(`PASS: ${width}px feedback storage failure, exact replay, queued state, and saved request retry`);
}

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_PATH });
  try {
    for (const width of [1440, 390]) {
      const page = await browser.newPage({ viewport: {width, height: 900} });
      const base = process.env.DASHBOARD_URL;
      const data = await (await page.request.get(base + "/api/snapshot")).json();
      const item = data.items[0];
      data.items = [item];
      data.runtime = { available: false };
      item.acceptance = null; item.historical_delivery = false;
      item.stored_state = item.effective_state = "User Action Required";
      const question = "Which change should proceed?";
      const evidence = data.transparency.items.find(row => row.item_id === item.item_id);
      evidence.user_action = { question, options: ["First change", "Second change"] };
      data.transparency.items = [evidence];
      const identity = { binding: "fixture", revision: item.revision, question };
      const job = { job: "fixture", item_id: item.item_id, status: "submitted", persisted: null, detail: "Your answer was saved for processing.", request_identity: identity };
      data.decisions = { enabled: true, csrf: "fixture", jobs: [], bindings: {
        [item.item_id]: { token: identity.binding, revision: item.revision, question }
      }};
      // A previous rejected attempt applies to the same binding. A refresh during
      // the new POST must not reopen its old form.
      data.decisions.jobs.push({...job, job: "older", status: "rejected", persisted: false});
      let release;
      const hold = new Promise(resolve => { release = resolve; });
      let outcome = job;
      let submitted;
      let replayed = false;
      let retried = false;
      await page.route(url => url.pathname === '/api/snapshot', route => route.fulfill({json: data}));
      await page.route("**/api/decisions", async route => {
        const request = route.request();
        if (request.postDataJSON().retry_job) {
          assert.deepEqual(request.postDataJSON(), {retry_job: job.job});
          retried = true;
          outcome = {...job, status: "applied", state: "Ready", persisted: true};
          await route.fulfill({json: outcome});
          return;
        }
        const operation = request.headers()["x-submission-operation"];
        assert.match(operation, /^[a-f0-9]{32}$/);
        if (!submitted) {
          submitted = {operation, body: request.postData()};
          await hold;
          data.decisions.jobs = [job];
          if (width === 390) data.decisions.csrf = "restarted-token";
          await route.abort("failed");
          return;
        }
        assert.deepEqual({operation, body: request.postData()}, submitted);
        if (request.headers()["x-decision-token"] !== data.decisions.csrf) {
          await route.fulfill({status: 403, json: {error: "A current same-origin decision form is required"}});
          return;
        }
        replayed = true;
        await route.fulfill({json: job});
      });
      await page.route("**/api/decisions/fixture", route => route.fulfill({json: outcome}));
      await page.goto(base);
      await page.getByRole("button", {name: "Filter work items: Needs action", exact: true}).click();
      const row = page.locator("#items .item-row").first();
      const actionCount = page.locator('[data-status="User Action Required"]');
      await page.getByRole("radio", { name: "First change", exact: true }).first().check();
      await page.getByRole("button", {name: "Submit decision", exact: true}).first().click();
      await row.getByText("Applying your answer", {exact: true}).waitFor();
      assert.equal(await actionCount.count(), 0);
      const assertLocked = async () => {
        assert.equal(await page.locator(".decision-form :is(input, textarea)").count(), 0);
        assert.equal(await page.getByRole("button", {name: "Submit decision", exact: true}).count(), 0);
      };
      await assertLocked();
      await Promise.all([page.waitForResponse(response => response.url().endsWith("/api/snapshot")),
        page.getByRole("button", {name: "Refresh", exact: true}).click()]);
      await row.getByText("Applying your answer", {exact: true}).waitFor();
      await assertLocked();
      const receipt = page.waitForResponse(response => response.ok() && response.url().endsWith("/api/decisions"));
      release();
      await receipt;
      assert(replayed);
      await page.reload();
      await page.getByRole("button", {name: "Filter work items: Applying your answer", exact: true}).click();
      await row.getByText("Applying your answer", {exact: true}).waitFor();
      assert.equal(await actionCount.count(), 0);
      await assertLocked();
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      if (process.env.SUBMISSION_SCREENSHOTS) {
        await page.getByText(/Your answer was saved for processing/).first().scrollIntoViewIfNeeded();
        await page.screenshot({path: `${process.env.SUBMISSION_SCREENSHOTS}/processing-${width}.png`});
      }
      outcome = {...job, status: "unknown", persisted: true, processing: "failed",
        detail: "Your exact answer was saved."};
      const retry = page.getByRole("button", {name: "Retry saved answer", exact: true}).first();
      await retry.waitFor();
      await page.getByText("Processing failed: Your exact answer was saved.", {exact: true}).first().waitFor();
      if (process.env.SUBMISSION_SCREENSHOTS) {
        await retry.scrollIntoViewIfNeeded();
        await page.screenshot({path: `${process.env.SUBMISSION_SCREENSHOTS}/failure-${width}.png`});
      }
      await retry.click();
      await row.getByText("Ready", {exact: true}).waitFor();
      assert(retried);
      await page.close();
      console.log(`PASS: ${width}px delayed response, exact replay, saved state after reload, processing failure, and exact retry`);
      await checkFeedback(browser, base, width);
    }
    const page = await browser.newPage();
    const base = process.env.DASHBOARD_URL;
    const data = await (await page.request.get(base + "/api/snapshot")).json();
    const item = data.items[0];
    data.items = [item];
    data.runtime = { available: false };
    item.acceptance = null; item.historical_delivery = false;
    item.stored_state = item.effective_state = "User Action Required";
    const question = "Which change should proceed?";
    const evidence = data.transparency.items.find(row => row.item_id === item.item_id);
    evidence.user_action = { question, options: ["First change", "Second change"] };
    const identity = { binding: "fixture", revision: item.revision, question };
    const job = { job: "fixture", item_id: item.item_id, status: "submitted", persisted: null, request_identity: identity };
    data.decisions = { enabled: true, csrf: "fixture", jobs: [], bindings: {
      [item.item_id]: { token: identity.binding, revision: item.revision, question }
    }};
    // A previous rejected attempt applies to the same binding. A refresh during
    // the new POST must not reopen its old form.
    data.decisions.jobs.push({...job, job: "older", status: "rejected", persisted: false});
    let release;
    const hold = new Promise(resolve => { release = resolve; });
    let applied = false;
    await page.route(url => url.pathname === '/api/snapshot', route => route.fulfill({json: data}));
    await page.route("**/api/decisions", async route => {
      await hold;
      data.decisions.jobs = [job];
      await route.fulfill({json: job});
    });
    await page.route("**/api/decisions/fixture", route => route.fulfill({json: applied
      ? {...job, status: "applied", state: "Ready", persisted: true} : job}));
    await page.goto(base);
    await page.getByRole("button", {name: "Filter work items: Needs action", exact: true}).click();
    const row = page.locator("#items .item-row").first();
    const actionCount = page.getByRole("button", {name: "Filter work items: Needs action", exact: true});
    await page.getByRole("radio", { name: "First change", exact: true }).first().check();
    await page.getByRole("button", {name: "Submit decision", exact: true}).first().click();
    await row.getByText("Applying your answer", {exact: true}).waitFor();
    assert.equal(await actionCount.count(), 0);
    const assertLocked = async () => {
      assert.equal(await page.locator(".decision-form :is(input, textarea)").count(), 0);
      assert.equal(await page.getByRole("button", {name: "Submit decision", exact: true}).count(), 0);
    };
    await assertLocked();
    await Promise.all([page.waitForResponse(response => response.url().endsWith("/api/snapshot")),
      page.getByRole("button", {name: "Refresh", exact: true}).click()]);
    await row.getByText("Applying your answer", {exact: true}).waitFor();
    await assertLocked();
    release();
    await page.waitForResponse(response => response.url().endsWith("/api/decisions"));
    await page.reload();
    await page.getByRole("button", {name: "Filter work items: Applying your answer", exact: true}).click();
    await row.getByText("Applying your answer", {exact: true}).waitFor();
    assert.equal(await actionCount.count(), 0);
    await assertLocked();
    applied = true;
    // A receipt alone does not move the item; wait for the persisted inventory.
    item.stored_state = item.effective_state = "Ready";
    await page.getByRole("button", {name: "Refresh", exact: true}).click();
    await page.getByRole("button", {name: "Filter work items: Ready", exact: true}).click();
    await row.getByText("Ready", {exact: true}).waitFor();
    console.log("PASS: submission, delayed processing, reload, and confirmed state");
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error); process.exitCode = 1;});

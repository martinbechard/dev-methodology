// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Presents and reconciles durable human decision workflows.

import { DecisionContextProvider, ContextRequest, useDecisionExplanation } from "./DecisionContext";
import { notifyFailure } from "../notifications";
import { createContext, useCallback, useContext, useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiError, loadItemSubmission, loadDecision, loadDeliveryAction, parseDecisionResult, parseDeliveryActionResult, retryDecision, retryDeliveryAction, submitDecision, submitDeliveryAction } from "../api";
import { cleanActionText, decisionFor, deliveryActionBinding, deliveryRecordCase, displayStatus, itemTitle } from "../dashboard-model";
import type { SnapshotRefresh } from "../hooks";
import type { DashboardSnapshot, DecisionResult, DeliveryActionKind, DeliveryActionPayload, DeliveryActionResult, JsonObject, LiveActivity, WorkItem } from "../model";
import { object, path, text } from "../model";
import { CopyIcon, EvidenceReferences } from "./Common";

interface DeliverySubmission {
  binding: string;
  action: DeliveryActionKind;
  payload: DeliveryActionPayload;
  operationId: string;
}

interface DecisionState {
  beginSubmission: (itemId: string) => boolean;
  endSubmission: (itemId: string) => void;
  pendingItems: ReadonlySet<string>;
  results: Map<string, DecisionResult>;
  drafts: Map<string, string>;
  choices: Map<string, string>;
  setResult: (itemId: string, result: DecisionResult) => void;
  setDraft: (itemId: string, draft: string) => void;
  setChoice: (itemId: string, choice: string) => void;
  deliveryResults: Map<string, DeliveryActionResult>;
  deliveryDrafts: Map<string, string>;
  deliveryModes: Map<string, DeliveryActionKind>;
  deliveryReconciliations: Map<string, DeliverySubmission>;
  setDeliveryResult: (itemId: string, result: DeliveryActionResult) => void;
  setDeliveryDraft: (key: string, draft: string) => void;
  setDeliveryMode: (itemId: string, mode: DeliveryActionKind | null) => void;
  reconcileDeliveryResult: (itemId: string, submission: DeliverySubmission | null) => void;
}

const DecisionContext = createContext<DecisionState | null>(null);

function decisionKey(itemId: string, question: unknown, options: unknown): string {
  return JSON.stringify([itemId, cleanActionText(question), Array.isArray(options) ? options.map(cleanActionText) : []]);
}

// The queue and detail views can describe the same question with different option text.
// Use the published question's identity for both views while its answer is in flight.
function formKey(snapshot: DashboardSnapshot, item: WorkItem, decision: JsonObject): string {
  const published = object(recordsForItem(snapshot, item.item_id).user_action);
  const options = published.question === decision.question ? published.options : decision.options;
  return decisionKey(item.item_id, decision.question, options);
}

function resultRank(result: DecisionResult): number {
  if (result.persisted === true) return 4;
  if (!["submitted", "unknown"].includes(result.status ?? "")) return 3;
  if (result.status === "unknown" && result.job) return 2;
  if (result.status === "submitted") return 1;
  return 0;
}

function deliveryResultRank(result: DeliveryActionResult): number {
  if (result.persisted === true) return 4;
  if (result.status === "rejected") return 3;
  if (result.status === "unknown") return 2;
  if (result.status === "submitted") return 1;
  return 0;
}

function deliveryResultTerminal(result: DeliveryActionResult): boolean {
  return result.persisted === true || result.status === "rejected";
}

// Keep pending receipts and their retry input only for this tab across navigation.
// The server remains authoritative; a pre-acknowledgement marker blocks resubmission
// until a new durable job appears, even if the first snapshot is still cached.
function restoredResults<T extends DecisionResult | DeliveryActionResult>(family: string): Map<string, T> {
  try {
    const saved: unknown = JSON.parse(sessionStorage.getItem(`backlog-pending-${family}`) ?? "[]");
    if (!Array.isArray(saved)) return new Map();
    return new Map(saved.filter(row => Array.isArray(row) && row.length === 2 && typeof row[0] === "string"
      && typeof object(row[1]).item_id === "string" && ["submitted", "unknown"].includes(String(object(row[1]).status)))
      .map(([key, result]) => [key, { ...result, restored: true,
        ...(!result.job ? { status: "unknown", detail: "Checking whether the submitted action was saved. Refresh to check its status before retrying." } : {}) }]));
  } catch { return new Map(); }
}

function retainPending(family: string, key: string, result: DecisionResult | DeliveryActionResult, jobs: unknown = []) {
  try {
    const saved = restoredResults<DecisionResult | DeliveryActionResult>(family);
    if (["submitted", "unknown"].includes(result.status ?? "")) {
      const known = Array.isArray(jobs) ? jobs.map(value => object(value).job).filter(job => typeof job === "string") : [];
      saved.set(key, { ...result, input: result.input ?? saved.get(key)?.input, submission_id: result.submission_id ?? saved.get(key)?.submission_id, known_jobs: result.known_jobs ?? known });
    } else saved.delete(key);
    sessionStorage.setItem(`backlog-pending-${family}`, JSON.stringify([...saved]));
  } catch {
    // Storage may be disabled; the server's saved jobs still restore acknowledged actions.
  }
}

/** Reconcile current forms with durable decision jobs and polling. */
export function DecisionProvider({ snapshot, onPersisted, children }: { snapshot: DashboardSnapshot; onPersisted: () => Promise<void>; children: (snapshot: DashboardSnapshot) => ReactNode }) {
  const [results, setResults] = useState<Map<string, DecisionResult>>(() => restoredResults("decisions"));
  const [drafts, setDrafts] = useState<Map<string, string>>(() => new Map([...restoredResults<DecisionResult>("decisions")].map(([key, result]) => [text(object(result.input).draft_key, key), text(object(result.input).draft, "")])));
  const [choices, setChoices] = useState<Map<string, string>>(() => new Map([...restoredResults<DecisionResult>("decisions")].map(([key, result]) => [key, text(object(result.input).choice, "")])));
  const [deliveryResults, setDeliveryResults] = useState<Map<string, DeliveryActionResult>>(() => restoredResults("delivery-actions"));
  const [deliveryDrafts, setDeliveryDrafts] = useState<Map<string, string>>(() => {
    const drafts = new Map<string, string>();
    for (const [id, result] of restoredResults<DeliveryActionResult>("delivery-actions")) {
      const payload = object(object(result.input).payload);
      for (const [field, suffix] of [["requested_changes", "request_changes"], ["title", "followup:title"], ["type", "followup:type"], ["requested_work", "followup:requested-work"]]) {
        if (typeof payload[field] === "string") drafts.set(`${id}:${suffix}`, payload[field]);
      }
    }
    return drafts;
  });
  const [deliveryModes, setDeliveryModes] = useState<Map<string, DeliveryActionKind>>(() => {
    const modes = new Map<string, DeliveryActionKind>();
    for (const [id, result] of restoredResults<DeliveryActionResult>("delivery-actions")) {
      const kind = object(result.input).kind;
      if (kind === "request_changes" || kind === "create_followup") modes.set(id, kind);
    }
    return modes;
  });
  const [deliveryReconciliations, setDeliveryReconciliations] = useState<Map<string, DeliverySubmission>>(new Map());
  const pollTimers = useRef(new Map<string, number>());
  const deliveryPollTimers = useRef(new Map<string, number>());
  const mounted = useRef(false);
  // A synchronous guard also covers two mounted forms activated before React renders.
  const submissions = useRef(new Set<string>());

  const replaceJobResult = useCallback((job: string, result: DecisionResult) => {
    setResults(previous => {
      const next = new Map(previous);
      for (const [key, current] of next) if (current.job === job) {
        retainPending("decisions", key, result);
        next.set(key, result);
      }
      return next;
    });
  }, []);

  const replaceDeliveryJobResult = useCallback((job: string, result: DeliveryActionResult) => {
    setDeliveryResults(previous => {
      const next = new Map(previous);
      for (const [key, current] of next) if (current.job === job) {
        retainPending("delivery-actions", key, result);
        next.set(key, result);
      }
      return next;
    });
    if (deliveryResultTerminal(result) && typeof result.item_id === "string") {
      setDeliveryReconciliations(previous => {
        if (!previous.has(result.item_id as string)) return previous;
        const next = new Map(previous);
        next.delete(result.item_id as string);
        return next;
      });
    }
  }, []);

  useLayoutEffect(() => {
    setResults(previous => {
      const next = new Map(previous);
      const hydrated = new Map<string, DecisionResult>();
      const jobs = path(snapshot, "decisions", "jobs");
      if (Array.isArray(jobs)) for (const value of jobs) {
        const result = object(value) as DecisionResult;
        if (typeof result.item_id !== "string") continue;
        const item = snapshot.items.find(candidate => candidate.item_id === result.item_id);
        if (!item) continue;
        const observed = object(object(path(snapshot, "decisions", "bindings"))[item.item_id]);
        const currentDecision = object(recordsForItem(snapshot, item.item_id).user_action);
        const key = item.stored_state === "Blocked"
          ? decisionKey(item.item_id, observed.question, [item.revision])
          : decisionKey(item.item_id, currentDecision.question, currentDecision.options);
        const requestIdentity = object(result.request_identity);
        const requestMatches = typeof observed.token === "string" && requestIdentity.binding === observed.token && requestIdentity.revision === item.revision;
        const terminalMatches = result.persisted === true && result.revision === item.revision && result.state === item.effective_state;
        if (requestMatches || terminalMatches) hydrated.set(key, result);
      }
      for (const [key, result] of hydrated) {
        const current = next.get(key);
        // A refresh can still contain the previous receipt while the POST is in flight.
        if (current?.submission_id && !current.job) continue;
        if (current?.status === "submitted" && !current.job && !current.restored) continue;
        if (current?.restored && !current.job && Array.isArray(current.known_jobs) && current.known_jobs.includes(result.job)) continue;
        const newerLocalRequest = Boolean(current?.job && current.job !== result.job && ["submitted", "unknown"].includes(current.status ?? ""));
        const weakerSameJob = Boolean(current?.job && current.job === result.job && resultRank(current) > resultRank(result));
        if (!newerLocalRequest && !weakerSameJob) {
          retainPending("decisions", key, result);
          next.set(key, result);
        }
      }
      return next;
    });
  }, [snapshot]);

  useLayoutEffect(() => {
    setDeliveryResults(previous => {
      const next = new Map(previous);
      const jobs = path(snapshot, "delivery_actions", "jobs");
      if (!Array.isArray(jobs)) return next;
      const latest = new Map<string, DeliveryActionResult>();
      for (const value of jobs) {
        let result: DeliveryActionResult;
        try {
          result = parseDeliveryActionResult(value);
        } catch {
          continue;
        }
        if (typeof result.item_id !== "string") continue;
        const operationId = deliveryReconciliations.get(result.item_id)?.operationId;
        if (!operationId || result.operation_id === operationId) latest.set(result.item_id, result);
      }
      for (const [itemId, result] of latest) {
        const current = next.get(itemId);
        if (current?.submission_id && !current.job) continue;
        if (current?.status === "submitted" && !current.job) continue;
        const operationId = deliveryReconciliations.get(itemId)?.operationId;
        const reconciledJob = Boolean(operationId && result.operation_id === operationId);
        const sameOperation = current?.job === result.job || Boolean(current?.operation_id && current.operation_id === result.operation_id);
        if (!current || reconciledJob || (current.restored && !current.job) || (sameOperation && deliveryResultRank(result) >= deliveryResultRank(current))) {
          retainPending("delivery-actions", itemId, result);
          next.set(itemId, result);
        }
      }
      return next;
    });
    setDeliveryReconciliations(previous => {
      const next = new Map(previous);
      let changed = false;
      const jobs = path(snapshot, "delivery_actions", "jobs");
      if (!Array.isArray(jobs)) return previous;
      for (const value of jobs) {
        let result: DeliveryActionResult;
        try {
          result = parseDeliveryActionResult(value);
        } catch {
          continue;
        }
        const operationId = typeof result.item_id === "string" ? next.get(result.item_id)?.operationId : undefined;
        if (operationId && result.operation_id === operationId && deliveryResultTerminal(result)) {
          next.delete(result.item_id as string);
          changed = true;
        }
      }
      return changed ? next : previous;
    });
  }, [deliveryReconciliations, snapshot]);

  useEffect(() => {
    mounted.current = true;
    const timers = pollTimers.current;
    const deliveryTimers = deliveryPollTimers.current;
    return () => {
      mounted.current = false;
      for (const timer of timers.values()) window.clearTimeout(timer);
      timers.clear();
      for (const timer of deliveryTimers.values()) window.clearTimeout(timer);
      deliveryTimers.clear();
    };
  }, []);

  useEffect(() => {
    const submitted = new Map<string, DecisionResult>();
    for (const result of results.values()) if (result.status === "submitted" && result.job) submitted.set(result.job, result);
    for (const [job, timer] of pollTimers.current) {
      if (submitted.has(job)) continue;
      window.clearTimeout(timer);
      pollTimers.current.delete(job);
    }
    for (const [job, result] of submitted) {
      if (pollTimers.current.has(job)) continue;
      const timer = window.setTimeout(() => {
        pollTimers.current.delete(job);
        void loadDecision(job).then(next => {
          if (!mounted.current) return;
          replaceJobResult(job, next);
          if (next.persisted === true) void onPersisted();
        }).catch(reason => {
          notifyFailure("decisions.request", "A work item decision could not be completed", reason);
          if (mounted.current) replaceJobResult(job, { ...result, status: "unknown", detail: reason instanceof Error ? reason.message : "The result could not be confirmed" });
        });
      }, 2_000);
      pollTimers.current.set(job, timer);
    }
  }, [onPersisted, replaceJobResult, results]);

  useEffect(() => {
    const submitted = new Map<string, DeliveryActionResult>();
    for (const result of deliveryResults.values()) if (result.status === "submitted" && result.job) submitted.set(result.job, result);
    for (const [job, timer] of deliveryPollTimers.current) {
      if (submitted.has(job)) continue;
      window.clearTimeout(timer);
      deliveryPollTimers.current.delete(job);
    }
    for (const [job, result] of submitted) {
      if (deliveryPollTimers.current.has(job)) continue;
      const timer = window.setTimeout(() => {
        deliveryPollTimers.current.delete(job);
        void loadDeliveryAction(job).then(next => {
          if (!mounted.current) return;
          replaceDeliveryJobResult(job, next);
          if (next.persisted === true) void onPersisted();
        }).catch(reason => {
          notifyFailure("delivery-actions.request", "A delivery action could not be completed", reason);
          if (mounted.current) replaceDeliveryJobResult(job, { ...result, status: "unknown", persisted: null, resolution: "none", detail: reason instanceof Error ? reason.message : "The result could not be confirmed" });
        });
      }, 2_000);
      deliveryPollTimers.current.set(job, timer);
    }
  }, [deliveryResults, onPersisted, replaceDeliveryJobResult]);

  useEffect(() => {
    const pending = [
      ...[...results].map(([key, result]) => ({ family: "decisions", key, result })),
      ...[...deliveryResults].map(([key, result]) => ({ family: "delivery-actions", key, result }))
    ].filter(({ result }) => !result.job && typeof result.submission_id === "string" && ["submitted", "unknown"].includes(result.status ?? ""));
    if (!pending.length) return;
    let cancelled = false;
    let polling = false;
    const timer = window.setInterval(() => {
      if (polling) return;
      polling = true;
      void Promise.all(pending.map(async ({ family, key, result }) => {
        try {
          const receipt = await loadItemSubmission(String(result.submission_id));
          if (!receipt || cancelled) return;
          const rejected = [400, 403, 409, 429].includes(receipt.http_status);
          const next = receipt.http_status === 202 ? object(receipt.result) : {
            status: rejected ? "rejected" : "unknown", persisted: rejected ? false : null,
            resolution: "none", created_item: null, detail: text(object(receipt.result).error, "Submission outcome could not be confirmed")
          };
          const resolved = { ...next, item_id: result.item_id };
          retainPending(family, key, resolved);
          if (family === "decisions") setResults(previous => new Map(previous).set(key, parseDecisionResult(resolved)));
          else {
            setDeliveryResults(previous => new Map(previous).set(key, parseDeliveryActionResult(resolved)));
            if (rejected || next.persisted === true) setDeliveryReconciliations(previous => {
              const remaining = new Map(previous);
              remaining.delete(key);
              return remaining;
            });
          }
          if (next.persisted === true) void onPersisted();
        } catch {
          // A missing acknowledgement is uncertain; never resubmit automatically.
        }
      })).finally(() => { polling = false; });
    }, 1_000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [deliveryResults, onPersisted, results]);

  const pendingItems = useMemo(() => new Set(
    [...results.values(), ...deliveryResults.values()]
      .filter(result => result.status === "submitted" && typeof result.item_id === "string")
      .map(result => result.item_id as string)
  ), [results, deliveryResults]);
  const value = useMemo<DecisionState>(() => ({
    beginSubmission: itemId => {
      if (submissions.current.has(itemId) || pendingItems.has(itemId)) return false;
      submissions.current.add(itemId);
      return true;
    },
    endSubmission: itemId => { submissions.current.delete(itemId); },
    pendingItems,
    results,
    drafts,
    choices,
    setResult: (key, result) => {
      retainPending("decisions", key, result, path(snapshot, "decisions", "jobs"));
      setResults(previous => new Map(previous).set(key, result));
    },
    setDraft: (key, draft) => setDrafts(previous => new Map(previous).set(key, draft)),
    setChoice: (key, choice) => setChoices(previous => new Map(previous).set(key, choice)),
    deliveryResults,
    deliveryDrafts,
    deliveryModes,
    deliveryReconciliations,
    setDeliveryResult: (key, result) => {
      retainPending("delivery-actions", key, result, path(snapshot, "delivery_actions", "jobs"));
      setDeliveryResults(previous => new Map(previous).set(key, result));
    },
    setDeliveryDraft: (key, draft) => setDeliveryDrafts(previous => new Map(previous).set(key, draft)),
    setDeliveryMode: (key, mode) => setDeliveryModes(previous => {
      const next = new Map(previous);
      if (mode) next.set(key, mode);
      else next.delete(key);
      return next;
    }),
    reconcileDeliveryResult: (key, submission) => setDeliveryReconciliations(previous => {
      const next = new Map(previous);
      if (submission) next.set(key, submission);
      else next.delete(key);
      return next;
    })
  }), [choices, deliveryDrafts, deliveryModes, deliveryReconciliations, deliveryResults, drafts, pendingItems, results, snapshot]);
  const displayed = useMemo(() => ({
    ...snapshot,
    items: snapshot.items.map(item => {
      if (item.effective_state !== "User Action Required") return item;
      const decision = object(recordsForItem(snapshot, item.item_id).user_action);
      const result = results.get(decisionKey(item.item_id, decision.question, decision.options));
      if (result?.status === "submitted") return { ...item, decisionDisplay: "Applying your answer" };
      if (result?.persisted === true && result.state && result.state !== "User Action Required") {
        return { ...item, decisionDisplay: result.state };
      }
      return item;
    })
  }), [results, snapshot]);
  return <DecisionContext.Provider value={value}><DecisionContextProvider csrf={text(path(snapshot, "decisions", "csrf"), "")}>{children(displayed)}</DecisionContextProvider></DecisionContext.Provider>;
}

function recordsForItem(snapshot: DashboardSnapshot, itemId: string): JsonObject {
  const values = path(snapshot, "transparency", "items");
  if (!Array.isArray(values)) return {};
  return object(values.find(value => object(value).item_id === itemId));
}

function useDecisionState(): DecisionState {
  const value = useContext(DecisionContext);
  if (!value) throw new Error("Decision state is unavailable");
  return value;
}

/** Render the valid controls and receipt state for one decision. */
export function DecisionControls({ snapshot, runtime, connected, item, decision, onPersisted }: {
  snapshot: DashboardSnapshot;
  runtime: LiveActivity | null;
  connected: boolean;
  item: WorkItem;
  decision: JsonObject;
  onPersisted: () => Promise<void>;
}) {
  const state = useDecisionState();
  const observed = object(object(path(snapshot, "decisions", "bindings"))[item.item_id]);
  const providerDecision = object(recordsForItem(snapshot, item.item_id).user_action);
  const binding = providerDecision.question === decision.question && observed.revision === item.revision && typeof observed.token === "string" ? observed.token : null;
  const contextEnabled = path(snapshot, "decisions", "context_enabled") === true;
  const explanation = useDecisionExplanation(binding, contextEnabled);
  const stateKey = formKey(snapshot, item, decision);
  const result = state.results.get(stateKey);
  const csrf = text(path(snapshot, "decisions", "csrf"), "");
  const options = Array.isArray(decision.options) ? decision.options.map(cleanActionText) : [];
  const question = cleanActionText(decision.question);
  const binary = options.length === 0 && !/\b(which|should|what)\b|can you enable/i.test(question);
  const choice = state.choices.get(stateKey) ?? (!binary && options.length === 0 ? "answer" : "");
  const draft = state.drafts.get(stateKey) ?? "";
  const [feedback, setFeedback] = useState("");
  const busy = state.pendingItems.has(item.item_id);
  const groupId = useId();
  const answerId = `${groupId}-answer`;

  const send = async () => {
    if (!binding || busy) return;
    if (!choice) { setFeedback("Choose your decision first."); return; }
    if (choice === "answer" && !draft.trim()) { setFeedback("Enter your answer first."); return; }
    if (choice === "cancel" && !window.confirm(`Cancel the work item “${itemTitle(item)}”? Its existing work and history will be preserved.`)) return;
    if (!state.beginSubmission(item.item_id)) return;
    const submissionId = crypto.randomUUID();
    state.setResult(stateKey, { item_id: item.item_id, submission_id: submissionId, input: { draft, choice }, status: "submitted", detail: "Submitting your decision…" });
    try {
      const next = await submitDecision(csrf, binding, choice === "allow" || choice === "cancel" ? choice : "answer", choice === "answer" ? draft : choice === "allow" || choice === "cancel" ? null : choice, submissionId);
      state.setResult(stateKey, { ...next, item_id: next.item_id ?? item.item_id });
      if (next.persisted === true) await onPersisted();
    } catch (reason) {
      notifyFailure("decisions.request", "A work item decision could not be completed", reason);
      const rejected = reason instanceof ApiError && [400, 403, 409, 429].includes(reason.status);
      state.setResult(stateKey, { item_id: item.item_id, submission_id: submissionId, status: rejected ? "rejected" : "unknown", detail: rejected
        ? `${reason.message}. Your answer is preserved; refresh and retry.`
        : `No confirmed update: ${reason instanceof Error ? reason.message : "Decision submission failed"}. Check the item before submitting again.` });
    } finally {
      state.endSubmission(item.item_id);
    }
  };

  const retry = async () => {
    if (!result?.job || busy || !state.beginSubmission(item.item_id)) return;
    const submissionId = crypto.randomUUID();
    state.setResult(stateKey, { ...result, submission_id: submissionId, status: "submitted", detail: "Retrying saved answer…" });
    try {
      const next = await retryDecision(csrf, result.job, submissionId);
      state.setResult(stateKey, { ...next, item_id: next.item_id ?? item.item_id });
      if (next.persisted === true) await onPersisted();
    } catch (reason) {
      notifyFailure("decisions.request", "A work item decision could not be completed", reason);
      state.setResult(stateKey, { ...result, submission_id: submissionId, status: "unknown", detail: `Retry could not be confirmed: ${reason instanceof Error ? reason.message : "Retry failed"}` });
    } finally {
      state.endSubmission(item.item_id);
    }
  };

  const canAnswer = Boolean(binding) && displayStatus(snapshot, runtime, connected, item) === "User Action Required";
  // A saved answer can leave a question pending; its receipt must not replace the remaining form.
  const needsFollowUp = result?.persisted === true && result.state === "User Action Required" && canAnswer
    && (result.processing === undefined || result.processing === "processed");
  if (result && result.status !== "rejected" && !needsFollowUp) {
    const failed = result.processing === "failed";
    const label = failed ? "Processing failed" : result.status === "already_resolved" ? "Previously resolved" : result.persisted === true ? "Decision recorded" : result.status === "submitted" ? "Processing decision" : "Result unconfirmed";
    return <div className="decision-form"><CopyIcon label="Copy question" value={() => question} /><p role="status" className={result.persisted === true && !failed ? "decision-success" : "notice"}>{label}: {result.detail ?? ""}</p>{result.status === "unknown" && result.job && <button type="button" disabled={busy} onClick={() => void retry()}>Retry saved answer</button>}{result.status === "unknown" && !result.job && <button type="button" onClick={() => void onPersisted()}>Check request status</button>}</div>;
  }

  if (!canAnswer) return <><CopyIcon label="Copy question" value={() => question} />{options.map(option => <p key={option}>{option}</p>)}</>;
  const entries: Array<[string, string]> = [...(binary ? [["allow", "Allow request"]] as Array<[string, string]> : options.map(option => [option, option] as [string, string])), ["answer", "Write an answer"], ["cancel", "Cancel item"]];
  return <div className="decision-form">
    <CopyIcon label="Copy question" value={() => question} />
    {needsFollowUp && <p role="status" className="notice">Answer recorded; follow-up needed: {result.detail ?? "The work item still has a pending question."}</p>}
    {result?.status === "rejected" && <p role="status" className="notice">Decision not applied: {result.detail ?? "The request was rejected without a confirmed update."}</p>}
    {contextEnabled && explanation.initial?.status === "submitted" && <p role="status" className="legend">Explaining what these choices change…</p>}
    {!contextEnabled && <p role="status">Choice explanations are unavailable. The dashboard operator must enable the context responder.</p>}
    {options.length === 0 && !binary && explanation.initial?.status === "complete" && <p className="decision-impact">{explanation.initial.context}</p>}
    {explanation.initial?.status === "failed" && <p role="status">Choice explanations could not be returned. Your decision is still pending. <button type="button" onClick={() => void explanation.state.send(binding as string, "", true)}>Retry explanation</button></p>}
    {explanation.initial?.status === "stale" && <p role="status">The question changed. Use Refresh to load its current choices and effects.</p>}
    <fieldset disabled={busy}><legend>Your decision</legend>{entries.map(([value, label]) => {
      const effect = value === "cancel" ? "Stops further work on this item; it does not undo application changes already delivered. Existing work and history are kept." : value === "answer" ? "The application effect depends on your answer. The agent checks what your answer authorizes before continuing." : explanation.initial?.effects?.find(entry => cleanActionText(entry.option) === label)?.effect;
      return <label key={value} className="decision-option"><input type="radio" name={`decision-${groupId}`} value={value} checked={choice === value} onChange={() => state.setChoice(stateKey, value)} /><span>{label}{effect && <small className="decision-effect">{effect}</small>}</span></label>;
    })}</fieldset>
    <div className="decision-answer" hidden={choice !== "answer"}><label htmlFor={answerId}>Your answer</label><textarea id={answerId} rows={3} maxLength={8000} disabled={busy} value={draft} onChange={event => state.setDraft(stateKey, event.target.value)} /></div>
    <button type="button" disabled={busy} onClick={() => void send()}>Submit decision</button>
    <p role="status" className="legend">{feedback}</p>
    <ContextRequest key={binding} binding={binding as string} enabled={contextEnabled} />
  </div>;
}

/** Render the current question or recorded decision for a work item. */
export function DecisionRecord({ snapshot, runtime, connected, item, onPersisted }: {
  snapshot: DashboardSnapshot; runtime: LiveActivity | null; connected: boolean; item: WorkItem; onPersisted: () => Promise<void>;
}) {
  const state = useDecisionState();
  const decision = decisionFor(snapshot, runtime, item);
  if (!decision?.question) return null;
  const current = displayStatus(snapshot, runtime, connected, item) === "User Action Required";
  const result = state.results.get(formKey(snapshot, item, decision));
  const applying = result?.status === "submitted";
  const showResolution = !applying && Boolean(decision.resolution) && !["unknown", "submitted"].includes(result?.status ?? "");
  const affected = Array.isArray(decision.affected_items) ? decision.affected_items.filter((entry): entry is string => typeof entry === "string") : [];
  return <section className="detail-section"><h3>{applying ? "Applying your answer" : current ? "Decision needed" : "Decision record"}</h3><p>{cleanActionText(decision.question)}</p>
    {affected.length > 0 && <details><summary>{affected.length} affected {affected.length === 1 ? "item" : "items"}</summary><ul>{affected.map((entry, i) => <li key={i}>{entry}</li>)}</ul></details>}
    {!applying && typeof decision.answer_guidance === "string" && decision.answer_guidance && <p>{decision.answer_guidance}</p>}
    <DecisionControls snapshot={snapshot} runtime={runtime} connected={connected} item={item} decision={decision} onPersisted={onPersisted} />{showResolution && <dl className="facts"><dt>{current ? "Decision status" : "Recorded resolution"}</dt><dd>{text(decision.resolution)}</dd></dl>}<EvidenceReferences references={decision.evidence_refs} itemId={item.item_id} /></section>;
}

const followUpTypes = ["Feature", "Defect", "Analysis", "Investigation"] as const;

function validActionText(value: string): boolean {
  return Boolean(value.trim()) && [...value].length <= 8_000;
}

/** Render the delivery disposition and context-only follow-up workflow for one delivered item. */
export function DeliveryActionPanel({ snapshot, item, onPersisted, onSelectItem }: {
  snapshot: DashboardSnapshot;
  item: WorkItem;
  onPersisted: SnapshotRefresh;
  onSelectItem: (itemId: string) => void;
}) {
  const state = useDecisionState();
  const recordCase = deliveryRecordCase(item);
  const binding = deliveryActionBinding(snapshot, item);
  const control = object(snapshot.delivery_actions);
  const enabled = control.enabled === true && typeof control.csrf === "string";
  const recordActions = recordCase === "active_pending"
    ? new Set<DeliveryActionKind>(["accept_delivery", "request_changes", "create_followup"])
    : new Set<DeliveryActionKind>(["create_followup"]);
  const actions = new Set((binding?.actions ?? []).filter(action => recordActions.has(action)));
  const result = state.deliveryResults.get(item.item_id);
  const mode = state.deliveryModes.get(item.item_id);
  const pendingSubmission = state.deliveryReconciliations.get(item.item_id);
  const busy = state.pendingItems.has(item.item_id);
  const reconciling = result?.status === "unknown" || Boolean(pendingSubmission);
  const requestedChangesKey = `${item.item_id}:request_changes`;
  const titleKey = `${item.item_id}:followup:title`;
  const typeKey = `${item.item_id}:followup:type`;
  const requestedWorkKey = `${item.item_id}:followup:requested-work`;
  const requestedChanges = state.deliveryDrafts.get(requestedChangesKey) ?? "";
  const followUpTitle = state.deliveryDrafts.get(titleKey) ?? "";
  const followUpType = state.deliveryDrafts.get(typeKey) ?? "Feature";
  const requestedWork = state.deliveryDrafts.get(requestedWorkKey) ?? "";
  const [feedback, setFeedback] = useState("");
  const [openingCreatedItemId, setOpeningCreatedItemId] = useState<string | null>(null);
  const [navigationFeedback, setNavigationFeedback] = useState<{ kind: "alert" | "status"; message: string } | null>(null);
  const pendingCreatedItemId = useRef<string | null>(null);
  const changesId = useId();
  const titleId = useId();
  const typeId = useId();
  const workId = useId();

  useEffect(() => {
    const createdItemId = pendingCreatedItemId.current;
    if (!createdItemId || !snapshot.items.some(candidate => candidate.item_id === createdItemId)) return;
    pendingCreatedItemId.current = null;
    setOpeningCreatedItemId(null);
    setNavigationFeedback(null);
    onSelectItem(createdItemId);
  }, [onSelectItem, snapshot]);

  if (recordCase === "none") {
    const acceptance = object(item.acceptance);
    if (acceptance.state !== "changes_requested") return null;
    const feedback = path(acceptance, "decision", "requested_changes");
    return <section className="detail-section" aria-labelledby={changesId}>
      <h3 id={changesId}>Requested changes</h3>
      {typeof feedback === "string" && <p>{feedback}</p>}
    </section>;
  }

  const start = (action: DeliveryActionKind) => {
    if (busy || reconciling) return;
    setFeedback("");
    state.setDeliveryMode(item.item_id, action);
    if (result?.persisted === true) state.setDeliveryResult(item.item_id, { status: "idle", persisted: null, resolution: "none" });
  };

  const cancel = () => {
    state.setDeliveryMode(item.item_id, null);
    setFeedback("");
    requestAnimationFrame(() => document.getElementById(mode === "request_changes" ? changesId + "-open" : titleId + "-open")?.focus());
  };

  const payloadFor = (action: DeliveryActionKind): DeliveryActionPayload | null => {
    if (action === "accept_delivery") return {};
    if (action === "request_changes") {
      if (!validActionText(requestedChanges)) {
        setFeedback(requestedChanges.trim() ? "Requested changes must be 8,000 characters or fewer." : "Explain the requested changes first.");
        return null;
      }
      return { requested_changes: requestedChanges };
    }
    if (!validActionText(followUpTitle) || !validActionText(requestedWork)) {
      setFeedback(!followUpTitle.trim() || !requestedWork.trim() ? "Enter a title and requested work first." : "Title and requested work must each be 8,000 characters or fewer.");
      return null;
    }
    if (!followUpTypes.includes(followUpType as typeof followUpTypes[number])) {
      setFeedback("Choose a supported work type.");
      return null;
    }
    return { title: followUpTitle, type: followUpType as typeof followUpTypes[number], requested_work: requestedWork };
  };

  const sendSubmission = async (submission: DeliverySubmission) => {
    const { binding: originalBinding, action, payload, operationId } = submission;
    if (!state.beginSubmission(item.item_id)) return;
    setFeedback("");
    const submissionId = crypto.randomUUID();
    state.setDeliveryResult(item.item_id, { item_id: item.item_id, submission_id: submissionId, input: { kind: action, payload }, status: "submitted", persisted: null, resolution: "none", detail: "Submitting delivery action…" });
    try {
      const next = await submitDeliveryAction(String(control.csrf), originalBinding, action, payload, operationId, submissionId);
      if (deliveryResultTerminal(next)) state.reconcileDeliveryResult(item.item_id, null);
      state.setDeliveryResult(item.item_id, { ...next, item_id: next.item_id ?? item.item_id });
      if (next.persisted === true) await onPersisted();
    } catch (reason) {
      notifyFailure("delivery-actions.request", "A delivery action could not be completed", reason);
      const rejected = reason instanceof ApiError && [400, 403, 409, 429].includes(reason.status);
      state.reconcileDeliveryResult(item.item_id, rejected ? null : submission);
      state.setDeliveryResult(item.item_id, {
        item_id: item.item_id,
        submission_id: submissionId,
        status: rejected ? "rejected" : "unknown",
        persisted: rejected ? false : null,
        resolution: "none",
        detail: rejected
          ? `Delivery action not applied: ${reason instanceof Error ? reason.message : "Request failed"}. Your draft is preserved.`
          : `${reason instanceof Error ? reason.message : "The response was lost"}. Your draft is preserved.`
      });
    } finally {
      state.endSubmission(item.item_id);
    }
  };

  const submit = (action: DeliveryActionKind) => {
    if (!binding || !enabled || busy || reconciling || !actions.has(action)) return;
    const payload = payloadFor(action);
    if (!payload) return;
    return sendSubmission({ binding: binding.token, action, payload, operationId: crypto.randomUUID().replaceAll("-", "") });
  };

  const retry = async () => {
    if (!result?.job || !enabled || busy || !state.beginSubmission(item.item_id)) return;
    const submissionId = crypto.randomUUID();
    state.setDeliveryResult(item.item_id, { ...result, submission_id: submissionId, status: "submitted", persisted: null, resolution: "none", detail: "Checking the saved delivery action…" });
    try {
      const next = await retryDeliveryAction(String(control.csrf), result.job, submissionId);
      state.setDeliveryResult(item.item_id, next);
      if (next.persisted === true) await onPersisted();
    } catch (reason) {
      notifyFailure("delivery-actions.request", "A saved delivery action could not be checked", reason);
      state.setDeliveryResult(item.item_id, { ...result, submission_id: submissionId, status: "unknown", persisted: null, resolution: "none", detail: reason instanceof Error ? reason.message : "The saved result could not be confirmed" });
    } finally {
      state.endSubmission(item.item_id);
    }
  };

  const openCreatedItem = async (createdItemId: string) => {
    if (openingCreatedItemId) return;
    pendingCreatedItemId.current = createdItemId;
    setOpeningCreatedItemId(createdItemId);
    setNavigationFeedback(null);
    try {
      await onPersisted({ cancelInFlight: true, propagateError: true, timeoutMs: 5_000 });
      if (pendingCreatedItemId.current !== createdItemId) return;
      setOpeningCreatedItemId(null);
      setNavigationFeedback({
        kind: "status",
        message: `Follow-up ${createdItemId} is not in the latest backlog snapshot. Retry to refresh again.`,
      });
    } catch (reason) {
      if (pendingCreatedItemId.current !== createdItemId) return;
      setOpeningCreatedItemId(null);
      setNavigationFeedback({
        kind: "alert",
        message: `The follow-up could not refresh: ${reason instanceof Error ? reason.message : "Snapshot unavailable"}`,
      });
      notifyFailure("delivery-actions.navigation", "The created follow-up could not be refreshed yet", reason, "The dashboard will open it after a later successful refresh.");
    }
  };

  const heading = recordCase === "active_pending" ? "Acceptance required" : recordCase === "active_legacy" ? "Legacy delivered work" : "Delivered work";
  const unavailable = !enabled || !binding;
  const reason = typeof control.reason === "string" && control.reason ? control.reason : "The local delivery-action runner or current source binding is unavailable.";
  const success = result?.persisted === true && ["accepted", "changes_requested", "followup_created"].includes(result.resolution);
  const createdItemId = result?.created_item?.item_id;
  const deliveryId = typeof object(item.acceptance).delivery_id === "string" ? String(object(item.acceptance).delivery_id) : null;
  const resultMessage = result?.status === "submitted"
    ? `Processing delivery action: ${result.detail ?? "Waiting for a saved result."}`
    : result?.status === "unknown"
      ? result.job ? "We couldn’t confirm your request. Retry it safely using the same saved request." : "We couldn’t confirm your request. Check its status before submitting again."
      : result?.detail;

  return <section className="detail-section delivery-actions" aria-labelledby={`${changesId}-heading`}>
    <h3 id={`${changesId}-heading`}>{heading}</h3>
    {recordCase === "active_pending" && !mode && <p>Review the delivery. Accept it to mark it Completed and archive it, or request changes to send it back for work.</p>}
    {recordCase === "accepted_archive" && <p>This delivery was accepted and archived. Create a separate follow-up for later work.</p>}
    {recordCase === "historical_archive" && <p>Create a follow-up to track additional work on this item.</p>}
    {recordCase === "active_legacy" && <p>This active legacy Completed record has no versioned acceptance delivery. Dev Backlog Steward must reconcile its authoritative delivery evidence; Accept and Request changes remain unavailable.</p>}
    {deliveryId && <details className="evidence-details"><summary>Delivery evidence</summary><div className="delivery-identity"><span className="detail-id">{deliveryId}</span><CopyIcon label="Copy delivery ID" value={() => deliveryId} /></div></details>}
    {recordCase === "active_pending" && binding && <ContextRequest binding={binding.token} enabled={path(snapshot, "decisions", "context_enabled") === true} delivery />}
    {result && result.status !== "idle" && <p role="status" className={success ? "decision-success" : result.status === "submitted" ? "legend" : "notice"}>{resultMessage}</p>}
    {result?.operation_id && <details className="evidence-details"><summary>Saved operation</summary><div className="delivery-identity"><span className="detail-id">{result.operation_id}</span><CopyIcon label="Copy saved operation ID" value={() => String(result.operation_id)} /></div></details>}
    {result?.status === "unknown" && result.job && !unavailable && <button type="button" disabled={!enabled || busy} onClick={() => void retry()}>Retry request</button>}
    {success && createdItemId && <button type="button" className="delivery-created-link" disabled={openingCreatedItemId === createdItemId} onClick={() => void openCreatedItem(createdItemId)} aria-label={openingCreatedItemId === createdItemId ? `Waiting to open follow-up ${createdItemId}` : pendingCreatedItemId.current === createdItemId ? `Retry opening follow-up ${createdItemId}` : `Open follow-up ${createdItemId}`}>{openingCreatedItemId === createdItemId ? "Waiting for follow-up…" : pendingCreatedItemId.current === createdItemId ? "Retry opening follow-up" : "Open created follow-up"}</button>}
    {navigationFeedback && <p role={navigationFeedback.kind} className="notice">{navigationFeedback.message}</p>}
    {unavailable && <><p className="notice">{reason} Your draft is preserved. </p><button type="button" onClick={() => void onPersisted()}>Refresh availability</button></>}
    {reconciling && !result?.job && !unavailable && <button type="button" onClick={() => void onPersisted()}>Check request status</button>}
    {pendingSubmission && !result?.job && enabled && <button type="button" disabled={busy} onClick={() => void sendSubmission(pendingSubmission)}>Retry same submission</button>}
    {!unavailable && !reconciling && (!mode || success) && <div className="delivery-action-buttons" role="group" aria-label="Delivery actions">
      {actions.has("accept_delivery") && <button type="button" disabled={busy} onClick={() => void submit("accept_delivery")}>Accept delivery</button>}
      {actions.has("request_changes") && <button type="button" disabled={busy} id={changesId + "-open"} onClick={() => start("request_changes")}>Request changes</button>}
      {actions.has("create_followup") && <button type="button" disabled={busy} id={titleId + "-open"} onClick={() => start("create_followup")}>Create follow-up</button>}
    </div>}
    {!unavailable && !reconciling && !success && mode === "request_changes" && <div className="delivery-action-form">
      <label htmlFor={changesId}>What needs to change?</label>
      <p id={changesId + "-help"}>Sending this feedback saves it for another round of work. Work can resume once its prerequisites are complete.</p>
      <textarea autoFocus aria-describedby={changesId + "-help"} id={changesId} rows={4} disabled={busy} value={requestedChanges} onChange={event => state.setDeliveryDraft(requestedChangesKey, event.target.value)} />
      <button type="button" disabled={busy} onClick={() => void submit("request_changes")}>Send feedback</button>
      <button type="button" disabled={busy} onClick={cancel}>Cancel</button>
    </div>}
    {!unavailable && !reconciling && !success && mode === "create_followup" && <div className="delivery-action-form">
      <label htmlFor={titleId}>Follow-up title</label>
      <input autoFocus id={titleId} disabled={busy} value={followUpTitle} onChange={event => state.setDeliveryDraft(titleKey, event.target.value)} />
      <label htmlFor={typeId}>Work type</label>
      <select id={typeId} disabled={busy} value={followUpType} onChange={event => state.setDeliveryDraft(typeKey, event.target.value)}>{followUpTypes.map(value => <option key={value} value={value}>{value}</option>)}</select>
      <label htmlFor={workId}>Requested work</label>
      <textarea id={workId} rows={5} disabled={busy} value={requestedWork} onChange={event => state.setDeliveryDraft(requestedWorkKey, event.target.value)} />
      <p className="legend">The follow-up keeps this work item as context. It does not add a dependency.</p>
      <button type="button" disabled={busy} onClick={() => void submit("create_followup")}>Create Ready follow-up</button>
      <button type="button" disabled={busy} onClick={cancel}>Cancel</button>
    </div>}
    {feedback && <p role="status" className="notice">{feedback}</p>}
  </section>;
}


/** Save a blocker comment through the provider before requesting another attempt. */
export function BlockedRetry({ snapshot, item, onPersisted }: {
  snapshot: DashboardSnapshot; item: WorkItem; onPersisted: () => Promise<void>;
}) {
  const state = useDecisionState();
  const observed = object(object(path(snapshot, "decisions", "bindings"))[item.item_id]);
  const key = decisionKey(item.item_id, observed.question, [item.revision]);
  const draftKey = decisionKey(item.item_id, "blocked-retry-comment", []);
  const draft = state.drafts.get(draftKey) ?? "";
  const result = state.results.get(key);
  const [open, setOpen] = useState(false);
  const [feedback, setFeedback] = useState("");
  const id = useId();
  if (item.stored_state !== "Blocked") return null;
  const available = typeof observed.token === "string" && observed.revision === item.revision;
  const busy = state.pendingItems.has(item.item_id);
  const send = async (retry = false) => {
    if (!available || busy) return;
    if (!retry && !draft.trim()) { setFeedback("Enter a comment first."); return; }
    if (!state.beginSubmission(item.item_id)) return;
    setFeedback("");
    const submissionId = crypto.randomUUID();
    state.setResult(key, { ...result, item_id: item.item_id, submission_id: submissionId, input: { draft, draft_key: draftKey, choice: "answer" }, status: "submitted", detail: "Saving your comment and requesting a retry…" });
    try {
      const csrf = text(path(snapshot, "decisions", "csrf"), "");
      const next = retry && result?.job
        ? await retryDecision(csrf, result.job, submissionId)
        : await submitDecision(csrf, text(observed.token), "retry_blocked", draft, submissionId);
      state.setResult(key, next);
      if (next.persisted === true) await onPersisted();
    } catch (reason) {
      notifyFailure("decisions.request", "A work item decision could not be completed", reason);
      const rejected = reason instanceof ApiError && [400, 403, 429].includes(reason.status);
      state.setResult(key, { ...result, item_id: item.item_id, submission_id: submissionId, status: rejected ? "rejected" : "unknown", detail: rejected
        ? "Comment not submitted. Refresh the item and retry; your draft is preserved."
        : `Update unconfirmed: ${reason instanceof Error ? reason.message : "Request failed"}. Check the item before retrying.` });
    } finally {
      state.endSubmission(item.item_id);
    }
  };
  return <section className="detail-section"><h3>Help unblock this item</h3>
    {!open && !result && <button type="button" onClick={() => setOpen(true)}>Add comment and retry</button>}
    {(open || result) && <div className="decision-form">
      {result && <p role="status" className={result.persisted === true ? "decision-success" : "notice"}>{result.detail}</p>}
      {result?.status === "unknown" && result.job && <button type="button" disabled={busy} onClick={() => void send(true)}>Retry saved request</button>}
      {(!result || result.status === "rejected") && <>
        <label htmlFor={id}>Comment to help unblock this item</label>
        <textarea id={id} rows={4} maxLength={8000} value={draft} onChange={event => state.setDraft(draftKey, event.target.value)} />
        <button type="button" disabled={!available || busy} onClick={() => void send()}>Save comment and retry</button>

      </>}
      {!available && <p className="notice">Comment submission is unavailable for this record. Refresh to check its current state.</p>}
      {feedback && <p role="status">{feedback}</p>}
    </div>}
  </section>;
}

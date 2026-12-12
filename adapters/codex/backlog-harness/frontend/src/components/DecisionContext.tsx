// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Keep explanation requests and drafts separate from human decisions.
import { createContext, useCallback, useContext, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { loadDecisionContext, requestDecisionContext } from "../api";
import type { ContextResult } from "../model";

type Entry = { binding: string; request: string; result: ContextResult };
interface ContextState {
  entries: Map<string, Entry>;
  drafts: Map<string, string>;
  expanded: Set<string>;
  submitted: Map<string, string>;
  selectRequest: (binding: string, request: string) => void;
  send: (binding: string, request: string, retry?: boolean) => Promise<void>;
  setDraft: (binding: string, draft: string) => void;
  expand: (binding: string) => void;
}
const Store = createContext<ContextState | null>(null);
const keyFor = (binding: string, request: string) => JSON.stringify([binding, request.trim()]);

export function DecisionContextProvider({ csrf, children }: { csrf: string; children: ReactNode }) {
  const [entries, setEntries] = useState<Map<string, Entry>>(new Map());
  const [drafts, setDrafts] = useState<Map<string, string>>(new Map());
  const [submitted, setSubmitted] = useState<Map<string, string>>(new Map());
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const inFlight = useRef(new Set<string>());
  const setResult = useCallback((key: string, binding: string, request: string, result: ContextResult) => {
    setEntries(previous => new Map(previous).set(key, { binding, request, result }));
  }, []);
  const send = useCallback(async (binding: string, request: string, retry = false) => {
    const key = keyFor(binding, request);
    if (inFlight.current.has(key)) return;
    const previous = entries.get(key)?.result;
    if (!retry && previous) return;
    inFlight.current.add(key);
    setResult(key, binding, request, { status: "submitted", detail: "Preparing context…", job: previous?.job });
    try {
      const result = await requestDecisionContext(csrf, binding, request, retry ? previous?.job : undefined);
      setResult(key, binding, request, result);
    } catch {
      setResult(key, binding, request, { status: "failed", job: previous?.job, detail: "Context could not be returned. Your request is preserved. Retry to check it again." });
    } finally { inFlight.current.delete(key); }
  }, [csrf, entries, setResult]);

  useEffect(() => {
    const pending = [...entries].filter(([, entry]) => entry.result.status === "submitted" && entry.result.job);
    if (!pending.length) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void Promise.all(pending.map(async ([key, entry]) => {
        try {
          const result = await loadDecisionContext(entry.result.job as string);
          if (!cancelled) setResult(key, entry.binding, entry.request, result);
        } catch {
          if (!cancelled) setResult(key, entry.binding, entry.request, { ...entry.result, status: "failed", detail: "The context response could not be checked. Retry your saved request." });
        }
      }));
    }, 1000);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [entries, setResult]);

  const value = useMemo(() => ({ entries, drafts, expanded, submitted, send,
    selectRequest: (binding: string, request: string) => setSubmitted(previous => new Map(previous).set(binding, request)),
    setDraft: (binding: string, draft: string) => setDrafts(previous => new Map(previous).set(binding, draft)),
    expand: (binding: string) => setExpanded(previous => new Set(previous).add(binding))
  }), [entries, drafts, expanded, submitted, send]);
  return <Store.Provider value={value}>{children}</Store.Provider>;
}

export function useDecisionExplanation(binding: string | null, enabled: boolean) {
  const state = useContext(Store);
  if (!state) throw new Error("Decision context is unavailable");
  const initial = binding ? state.entries.get(keyFor(binding, ""))?.result : undefined;
  useEffect(() => {
    if (binding && enabled && !initial) void state.send(binding, "");
  }, [binding, enabled, initial, state]);
  return { state, initial };
}

export function ContextRequest({ binding, enabled, delivery = false }: { binding: string; enabled: boolean; delivery?: boolean }) {
  const { state } = useDecisionExplanation(binding, enabled && !delivery);
  const id = useId();
  const input = useRef<HTMLTextAreaElement>(null);
  const draft = state.drafts.get(binding) ?? "";
  const expanded = state.expanded.has(binding);
  const entry = [...state.entries.values()].filter(value => value.binding === binding && value.request !== "").at(-1);
  const submitted = state.submitted.get(binding) ?? null;
  const result = submitted !== null ? state.entries.get(keyFor(binding, submitted))?.result : entry?.result;
  const busy = result?.status === "submitted";
  const submit = (retry = false) => {
    const request = retry && submitted !== null ? submitted : draft;
    state.selectRequest(binding, request);
    void state.send(binding, request, retry);
  };
  return <div className="context-request">
    <button type="button" className="secondary" aria-expanded={expanded} aria-controls={`${id}-form`} onClick={() => { state.expand(binding); window.setTimeout(() => input.current?.focus(), 0); }}>Give me more context</button>
    {expanded && <div id={`${id}-form`}>
      <label htmlFor={`${id}-input`}>What would help you decide? (optional)</label>
      <textarea ref={input} id={`${id}-input`} rows={2} maxLength={8000} value={draft} onChange={event => state.setDraft(binding, event.target.value)} />
      <p className="legend">Leave this blank for an overview. Asking keeps the {delivery ? "delivery" : "decision"} pending.</p>
      <button type="button" disabled={!enabled || busy} onClick={() => submit()}>Request context</button>
      {!enabled && <p role="status">The dashboard operator must enable the context responder.</p>}
      {result && <div aria-live="polite" aria-busy={busy}>
        {result.status === "complete" ? <p className="context-response">{result.context}</p> : <p role={result.status === "failed" ? "alert" : "status"}>{result.detail}</p>}
        {result.status === "failed" && <button type="button" onClick={() => submit(true)}>Retry context request</button>}
        {result.status === "stale" && <p>Use Refresh to load the current {delivery ? "delivery" : "question"}.</p>}
      </div>}
    </div>}
  </div>;
}

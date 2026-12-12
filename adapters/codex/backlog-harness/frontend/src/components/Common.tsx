// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Provides shared visual primitives and safe evidence disclosure.

import { notifyFailure } from "../notifications";
import { createContext, Fragment, useCallback, useContext, useEffect, useId, useRef, useState, type ReactNode } from "react";
import { loadEvidence } from "../api";
import type { EvidenceResult, JsonObject } from "../model";
import { displayDate, displayWords, object, records, text } from "../model";

/** Render a normalized status badge. */
export function Badge({ children }: { children: ReactNode }) {
  const label = text(children);
  return <span className={`badge ${label.toLowerCase().replace(/[^a-z]/g, "")}`}>{label === "Waiting" ? "Queued" : label.replaceAll("_", " ")}</span>;
}

/** Render an explicit empty-state message. */
export function Empty({ children }: { children: ReactNode }) {
  return <p className="empty">{children}</p>;
}

/** Render named facts as an accessible description list. */
export function Facts({ entries }: { entries: Array<[string, ReactNode]> }) {
  return <dl className="facts">{entries.map(([name, value], index) => <Fragment key={`${name}-${index}`}><dt>{name}</dt><dd>{value}</dd></Fragment>)}</dl>;
}

/** Render a titled detail section. */
export function DetailSection({ title, children, className = "" }: { title: string; children: ReactNode; className?: string }) {
  return <section className={`detail-section ${className}`.trim()}><h3>{title}</h3>{children}</section>;
}

/** Render an icon-only copy control with accessible feedback. */
export function CopyIcon({ label, value }: { label: string; value: () => string }) {
  const [message, setMessage] = useState(label);
  return <button type="button" className="copy-icon" aria-label={label} title={message} onClick={async () => {
    try { await navigator.clipboard.writeText(value()); setMessage("Copied"); }
    catch (reason) { notifyFailure("clipboard.write", "Copy failed", reason, "Select the text and use your browser’s Copy command."); setMessage("Copy failed — select the text and use your browser’s Copy command"); }
  }}><svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d="M8 8h12v12H8z M16 8V4H4v12h4" fill="none" stroke="currentColor" strokeWidth="1.8" /></svg></button>;
}

interface EvidenceContextValue {
  openEvidence: (reference: string, itemId?: string) => void;
}

const EvidenceContext = createContext<EvidenceContextValue | null>(null);

/** Access the shared evidence-dialog controller. */
export function useEvidenceDialog(): EvidenceContextValue {
  const value = useContext(EvidenceContext);
  if (!value) throw new Error("Evidence dialog is unavailable");
  return value;
}

function ScreenshotGallery({ content }: { content: JsonObject }) {
  const gallery = useRef<HTMLElement>(null);
  const [index, setIndex] = useState(0);
  const [broken, setBroken] = useState<string[]>([]);
  const images = records(content.images);
  const current = images[index];
  if (content.state !== "available" || !current) return <p className="notice">Screenshots are unavailable. {text(content.reason, "Refresh the work item to check its evidence.")}</p>;
  const url = text(current.url);
  const moveImage = (step: number) => {
    gallery.current?.focus();
    setIndex(value => Math.max(0, Math.min(images.length - 1, value + step)));
  };
  return <section ref={gallery} className="screenshot-gallery" aria-label="Screenshot gallery" onKeyDown={event => {
    if (event.key === "ArrowLeft") { event.preventDefault(); moveImage(-1); }
    if (event.key === "ArrowRight") { event.preventDefault(); moveImage(1); }
  }} tabIndex={0}>
    <p aria-live="polite">{index + 1} of {images.length}: {text(current.caption)} — {text(current.viewport_name)}</p>
    {broken.includes(url) ? <p role="alert">This screenshot could not be opened. Refresh the item to check the retained artifact.</p> :
      <img src={url} alt={`${text(current.caption)} (${text(current.viewport_name)})`} onError={() => setBroken(values => [...values, url])} />}
    {images.length > 1 && <nav aria-label="Screenshot selection"><button disabled={index === 0} onClick={() => moveImage(-1)}>Previous</button><button disabled={index === images.length - 1} onClick={() => moveImage(1)}>Next</button></nav>}
  </section>;
}

/** Open valid retained screenshots without treating missing artifacts as acceptance. */
export function ScreenshotControl({ evidence, itemId }: { evidence: unknown; itemId: string }) {
  const { openEvidence } = useEvidenceDialog();
  const state = object(evidence);
  if (!state.state || state.state === "not_required") return null;
  const label = `View screenshots for ${itemId}`;
  if (state.state !== "available") return <p className="notice">Screenshots unavailable: {text(state.reason, "Required screenshot evidence is missing.")}</p>;
  return <button type="button" className="screenshot-control" aria-label={label} title={label} onClick={() => openEvidence("screenshots", itemId)}><svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M3 5h18v15H3z M3 16l5-5 4 4 3-3 6 6" fill="none" stroke="currentColor" strokeWidth="1.8"/><circle cx="16" cy="9" r="2" fill="currentColor"/></svg><span>View screenshots</span></button>;
}

// Transport identities and duplicate projections remain inspectable in the raw view.
const recordMetadata = new Set(["revision", "dispatch_revision", "provider_revision", "modified", "date_provenance", "identity_provenance", "schema_version", "delivery_id", "decision_id", "operation_id", "event_id", "activity_id", "execution_id", "canonical_execution_id", "protocol", "path", "locator", "workspace", "project", "evidence", "evidence_refs", "delivery_action_receipts", "active", "eligible", "delivery_satisfied", "historical_delivery", "priority_rank", "line", "time_evidence"]);
const recordLabels: Record<string, string> = { item_id: "Work item ID", stored_state: "Recorded status", effective_state: "Status", provider_state: "Recorded status", user_action: "User decision", provider_blocker: "Blocker", acceptance: "Delivery acceptance", activity_updates: "Activity", completion: "Delivery method" };

function recordLabel(key: string): string {
  const label = recordLabels[key] ?? displayWords(key);
  return label.charAt(0).toUpperCase() + label.slice(1);
}

function recordEntries(value: JsonObject): Array<[string, unknown]> {
  return Object.entries(value).filter(([key, entry]) => !recordMetadata.has(key) && hasRecordValue(entry));
}

function hasRecordValue(value: unknown): boolean {
  if (value === null || value === undefined || value === "") return false;
  if (Array.isArray(value)) return value.some(hasRecordValue);
  if (typeof value === "object") return recordEntries(object(value)).length > 0;
  return true;
}

/** Present nested public facts as labels and lists, without interpreting content as HTML. */
function RecordValue({ value }: { value: unknown }) {
  if (Array.isArray(value)) return <ul className="record-list">{value.filter(hasRecordValue).map((entry, index) => <li key={index}><RecordValue value={entry} /></li>)}</ul>;
  if (value !== null && typeof value === "object") return <dl className="record-facts">{recordEntries(object(value)).map(([key, entry]) => <Fragment key={key}><dt>{recordLabel(key)}</dt><dd><RecordValue value={entry} /></dd></Fragment>)}</dl>;
  return <span className="record-value">{typeof value === "boolean" ? value ? "Yes" : "No" : String(value)}</span>;
}

function FormattedRecord({ content }: { content: JsonObject }) {
  const entries = records(content.records);
  // Provider references also match shortened blocker/decision envelopes; the full row includes them.
  const fullRecords = entries.filter(entry => Object.keys(object(entry.record)).length > 0);
  return <div className="formatted-record">{(fullRecords.length ? fullRecords : entries).map((entry, index) => {
    const { title, item_id: id, effective_state: status, stored_state: stored, source_evidence: sourceEvidence,
      type, owner, work_category: category, created_at: created, updated_at: updated, acceptance,
      measurement_coverage: measurementCoverage, ...details } = object(entry.record);
    // The envelope repeats the record's decision and status. Keep only extra context once.
    const { record: _record, item_id: _id, provider_state: _state, ...context } = entry;
    for (const key of Object.keys(context)) if (JSON.stringify(context[key]) === JSON.stringify(details[key])) delete context[key];
    const blocker = object(context.blocker);
    if (hasRecordValue(details.provider_blocker) || !hasRecordValue(blocker.reason) && !hasRecordValue(blocker.next_action)) delete context.blocker;
    // Envelope decisions may be shortened. The provider record retains the complete answer.
    if (hasRecordValue(details.user_action)) delete context.user_action;
    const overview = { item_id: id ?? entry.item_id, effective_state: status ?? entry.provider_state,
      ...(stored && stored !== status ? { stored_state: stored } : {}), type, owner, work_category: category,
      created_at: created, updated_at: updated, ...context, ...details };
    const source = object(sourceEvidence);
    // A successful source read sets record_location. Read/revision failures must stay visible.
    const coverage = source.record_location && Array.isArray(source.coverage_gaps) ? source.coverage_gaps : [];
    const limitations = [...new Set([source.issues, source.gaps, source.coverage_gaps]
      .flatMap(value => Array.isArray(value) ? value : []).filter((value): value is string => typeof value === "string" && value.trim().length > 0))];
    const issues = limitations.filter(value => !coverage.includes(value));
    return <section className="record-section" key={index}>
      <h3>{text(title, "Work item record")}</h3>
      {issues.length > 0 && <section className="notice"><h4>Record limitations</h4><RecordValue value={issues} /></section>}
      <RecordValue value={overview} />
      {hasRecordValue(acceptance) && <details className="evidence-details"><summary>Delivery acceptance</summary><RecordValue value={acceptance} /></details>}
      {(hasRecordValue(coverage) || hasRecordValue(measurementCoverage)) && <details className="evidence-details"><summary>Record coverage</summary>
        <RecordValue value={{ source_coverage: coverage, measurement_coverage: measurementCoverage }} />
      </details>}
      {records(source.sections).map((section, sectionIndex) => <section className="record-source-section" key={sectionIndex}>
        <h4>{text(section.section, "Recorded details")}</h4>
        <dl className="record-facts">{records(section.fields).filter(field => hasRecordValue(field.value)).map((field, fieldIndex) =>
          <Fragment key={fieldIndex}><dt>{text(field.label, "Details")}</dt><dd><RecordValue value={field.value} /></dd></Fragment>)}</dl>
      </section>)}
    </section>;
  })}</div>;
}

function EvidenceBody({ result, openEvidence, raw }: { result: EvidenceResult; openEvidence: (reference: string, itemId?: string) => void; raw: boolean }) {
  const content = object(result.content);
  const { document_text: documentText, ...artifactMetadata } = content;
  useEffect(() => {
    for (const binding of records(object(result.content).accepted_bindings)) {
      if (typeof binding.artifact_url === "string") {
        try { new URL(binding.artifact_url); }
        catch (reason) { notifyFailure("evidence.link", "An artifact link is invalid", reason, "Check the artifact URL in the work item evidence."); }
      }
    }
  }, [result]);
  if (result.kind === "screenshots") return <ScreenshotGallery key={result.item_id} content={content} />;
  if (result.kind === "provider") return <>
    {result.coverage && <p className="legend">{result.coverage}</p>}
    {raw ? <pre className="evidence-json">{JSON.stringify(result.content ?? {}, null, 2)}</pre> : <FormattedRecord content={content} />}
  </>;
  return <>
    <Facts entries={[["Reference", result.reference ?? "Unknown"], ["Type", displayWords(result.kind)], ["Item", result.item_id ?? "General evidence"]]} />
    {result.coverage && <p className="notice">{result.coverage}</p>}
    {records(content.supporting_references).length > 0 && <section><h3>Supporting evidence</h3>{records(content.supporting_references).map((reference, index) => {
      const label = text(reference.reference);
      if (reference.available) return <button key={`${label}-${index}`} className="evidence-link" onClick={() => openEvidence(label, text(reference.item_id, "") || undefined)}>{label}</button>;
      if (typeof reference.url === "string") return <a key={`${label}-${index}`} className="evidence-link" href={reference.url} target="_blank" rel="noopener noreferrer">{label}</a>;
      return <p key={`${label}-${index}`} className="legend">{label} — referenced source is not available in this snapshot</p>;
    })}</section>}
    {result.kind === "artifact" ? <>
      <p>{text(content.artifact, "Recorded artifact")}</p>
      {typeof documentText === "string" && <section aria-label="Document preview"><h3>Current document</h3><pre className="evidence-json">{documentText}</pre></section>}
      <p className="legend">Checked {displayDate(content.checked_at)}. {text(content.scope, "")}</p>
      {Boolean(content.gap ?? content.link_gap) && <p className="notice">{text(content.gap ?? content.link_gap)}</p>}
      {records(content.accepted_bindings).map((binding, index) => {
        const matches = binding.current_matches_accepted;
        const message = matches === true ? "The current file matches the approved commit." : matches === false ? "The current file differs from the approved commit. Check the changes before relying on it." : "The file could not be compared with the approved commit.";
        let link: URL | null = null;
        if (typeof binding.artifact_url === "string") {
          try { const candidate = new URL(binding.artifact_url); if (candidate.protocol === "https:" && candidate.hostname === "github.com") link = candidate; } catch { link = null; }
        }
        return <div key={`${text(binding.commit, "binding")}-${index}`}><p className={matches === true ? "legend" : "notice"}>{message}</p>{link && <><a className="evidence-link" href={link.href} target="_blank" rel="noopener noreferrer">Open accepted artifact on GitHub</a></>}</div>;
      })}
      <details className="evidence-details"><summary>File hashes and recorded commits</summary><pre className="evidence-json">{JSON.stringify(artifactMetadata, null, 2)}</pre></details>
    </> : <pre className="evidence-json">{JSON.stringify(result.content ?? {}, null, 2)}</pre>}
  </>;
}

/** Provide one safe, navigable evidence dialog for the dashboard. */
export function EvidenceProvider({ children }: { children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const scrollArea = useRef<HTMLDivElement>(null);
  const request = useRef<AbortController | null>(null);
  const [reference, setReference] = useState("");
  const [itemId, setItemId] = useState<string | undefined>();
  const [result, setResult] = useState<EvidenceResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [raw, setRaw] = useState(false);

  const openEvidence = useCallback((nextReference: string, nextItemId?: string) => {
    setReference(nextReference); setItemId(nextItemId); setResult(null); setError(null); setLoading(true);
    setRaw(false);
    scrollArea.current?.scrollTo(0, 0);
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
  }, []);

  useEffect(() => {
    if (!loading || !reference) return;
    request.current?.abort();
    setError(null);
    const controller = new AbortController(); request.current = controller;
    void loadEvidence(reference, itemId, controller.signal).then(value => { if (!controller.signal.aborted) setResult(value); }).catch(reason => {
      notifyFailure("common.request", "Source details could not be loaded", reason);
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Evidence unavailable");
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [itemId, loading, reference]);

  const close = () => { request.current?.abort(); dialog.current?.close(); setLoading(false); };
  return <EvidenceContext.Provider value={{ openEvidence }}>{children}<dialog ref={dialog} id="evidence-dialog" aria-labelledby="evidence-title" onCancel={close} onKeyDown={event => {
    if (event.key !== "Tab") return;
    // Native modal focus can reach browser chrome; wrap at the visible content boundaries.
    const controls = Array.from(event.currentTarget.querySelectorAll<HTMLElement>("button, a[href], input, select, textarea, summary, [tabindex]"))
      .filter(node => node.tabIndex >= 0 && !node.matches(":disabled") && node.getClientRects().length > 0 && getComputedStyle(node).visibility !== "hidden");
    const first = controls[0], last = controls.at(-1);
    if (event.shiftKey && document.activeElement === first && last) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last && first) { event.preventDefault(); first.focus(); }
  }}><div className="dialog-heading"><h2 id="evidence-title">{result?.title ?? "Evidence"}</h2><div className="evidence-controls">
    {result?.kind === "provider" && <button type="button" aria-controls="evidence-content" onClick={() => { setRaw(value => !value); scrollArea.current?.scrollTo(0, 0); }}>{raw ? "Show formatted" : "Show raw"}</button>}
    <button onClick={close} autoFocus>Close</button></div></div><div ref={scrollArea} id="evidence-content" role="region" aria-label="Evidence content" tabIndex={0} aria-live="polite">
    {loading && <p className="muted">Loading recorded evidence…</p>}
    {error && <><p className="notice">Evidence could not be opened: {error}</p><button onClick={() => setLoading(true)}>Try again</button></>}
    {result && <EvidenceBody result={result} openEvidence={openEvidence} raw={raw} />}
  </div></dialog></EvidenceContext.Provider>;
}

/** Render expandable, openable evidence references. */
export function EvidenceReferences({ references, itemId }: { references: unknown; itemId?: string }) {
  const { openEvidence } = useEvidenceDialog();
  const refs = [...new Set((Array.isArray(references) ? references : references ? [references] : []).map(value => text(value)))];
  const disclosureId = useId();
  if (!refs.length) return null;
  return <details className="evidence-details" data-preserve-key={`${disclosureId}:${itemId ?? ""}`}><summary>Evidence references ({refs.length})</summary>{refs.map(reference => reference === "[local path]" ? <p key={reference} className="legend">The historical record contains a redacted local path; no openable reference was recorded.</p> : <button key={reference} className="evidence-link" onClick={() => openEvidence(reference, itemId)}>{reference}</button>)}</details>;
}

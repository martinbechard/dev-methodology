// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Present source-backed decision context before delivery actions.
import type { WorkItem } from "../model";
import { object, records, text } from "../model";

// Collapse only complete receipt-housekeeping sentences. Keep every other source
// sentence, including unfamiliar scope qualifications and negative outcomes.
export function acceptanceExcerpt(value: string): string {
  const sentences = Array.from(new Intl.Segmenter("en", { granularity: "sentence" }).segment(value), part => part.segment.trim());
  const metadata = [
    /^Accepted candidate: [0-9a-f]{40}\.$/i,
    /^Delivered on configured local main at [0-9a-f]{40} and activated at https?:\s*\/\/\S+ from that committed dashboard package\.$/i,
    /^\[Delivery verification and artifact mapping\].* retains the exact checks, deployment, earlier failed\/interrupted checks, preservation proof and included-defect disposition\.$/i,
    /^Earlier development and handoff statements are history, superseded by this verified delivery\.$/i,
    /^No direct dependents require a transition\.$/i,
    /^No remote push was configured\.$/i,
    /^The assigned candidate worktree remains clean and retained\.$/i,
    /^Awaiting acceptance stays in the active queue\.$/i,
    /^The human may accept delivery, request changes, or create a follow-up\.$/i,
    /^No acceptance was inferred and no record was archived\.$/i,
    /^The integrated runner rejected a concurrent unrelated human acceptance in its whole-backlog check; target-specific committed-byte reconciliation confirms the delivered product was unchanged\.$/i,
    /^\d+ focused Python tests passed on primary main in [\d.]+ seconds using the six commands\/files named in the parent handoff\.$/i,
    /^Runtime metadata contract passed\.$/i,
    /^The reviewed current-main rebuild passed TypeScript, hooks lint and Vite build\.$/i,
    /^Whitespace checks passed\.$/i,
    /^The watchdog timeout in [0-9a-f]{7,40} is preserved above as history\.$/i,
    /^This defect belongs to the accepted [a-z0-9-]+ execution, as recorded before integration\.$/i,
    /^No separate execution or user decision remains\.$/i,
    /^The harness timeout and Awaiting Review recovery occurred during this delivery and remain history\.$/i,
    /^Owner was Unowned at readback; there is no separate active implementation to supersede\.$/i
  ];
  return sentences.filter(sentence => !metadata.some(pattern => pattern.test(sentence))).join(" ") || value;
}

function Excerpts({ facts, missing, kind }: { facts: unknown; missing: string; kind?: "change" | "evidence" }) {
  const values = [...new Set(records(facts).map(fact => text(fact.value, "").trim()).filter(Boolean))];
  if (!values.length) return <p className="notice">{missing}</p>;
  const clean = (value: string) => value.replace(/^[-*] /, "").replaceAll("`", "").replaceAll("**", "");
  const full = values.join(" ");
  const display = kind ? acceptanceExcerpt(full) : full;
  return <div>{kind ? <p>{clean(display)}</p> : values.map((value, index) => <p key={index}>{clean(value)}</p>)}
    {display !== full && <details className="evidence-details"><summary>Complete source {kind === "change" ? "delivery account" : "verification"}</summary>{values.map((value, index) => <p key={index}>{clean(value)}</p>)}</details>}
  </div>;
}

export function AcceptanceContext({ item }: { item: WorkItem }) {
  const context = object(object(item.source_evidence).acceptance_context);
  return <section className="detail-section acceptance-context" aria-label="Delivery context">
    <h3>What you are reviewing</h3>
    <h4>Original problem</h4>
    <Excerpts facts={context.problem} missing="The original problem is not recorded in the available decision context." />
    <h4>Delivered change</h4>
    <Excerpts facts={context.delivered_change} kind="change" missing="The delivered behavior is not recorded in the available decision context. Verification alone does not explain what changed." />
    <h4>Acceptance checks</h4>
    <Excerpts facts={context.checks} missing="Acceptance checks are not recorded in the available decision context." />
    <h4>Supporting evidence</h4>
    <Excerpts facts={context.evidence} kind="evidence" missing="Supporting delivery evidence is not recorded in the available decision context." />
    {records(context.requirements).length > 0 && <details className="evidence-details" key={item.item_id}>
      <summary>Original requirements</summary>
      <Excerpts facts={context.requirements} missing="" />
    </details>}
  </section>;
}

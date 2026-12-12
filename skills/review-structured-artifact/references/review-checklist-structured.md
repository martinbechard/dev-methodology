# Structured Artifact Review Checklist

Use this Review Checklist for any structured design, plan, architecture, workflow, or rules document review.

## Completion Format

For every question record:

- Status: pass, fail, question, or n/a.
- Question: copy the objective question being answered.
- Evidence type: exact quotation, summary, assessment, or not applicable.
- Evidence source: name the target, input, checklist, or retained response used.
- Evidence: record exact source text for an exact quotation, or clearly labeled summary or derived assessment text.
- Assessment: explain why the evidence passes, fails, is unclear, or is not applicable.
- Correction: state the expected change for failed or questionable items.
- Authority: cite the directive, source, contract, or project rule that supports the correction.
- Impact: state the practical consequence if the issue remains unresolved.
- Exact target location: cite a repository-local path and location, or state why no target location applies.

Do not mark pass without evidence. The label Quoted evidence: is not an additional checklist field; use Evidence with Evidence type: exact quotation. Every exact quotation must occur in the named source after CRLF and LF normalization. The literal [omitted] marker may replace intervening text only when the retained segments occur exactly and in order. Label paraphrases as summaries and derived judgments as assessments. For n/a, record not applicable with a reason instead of inventing quoted evidence.

Assign one deterministic ID to every completed question. Use STRUCT- followed
by the first 12 lowercase hexadecimal characters of the SHA-256 digest of the
exact UTF-8 question text without the Question: label or surrounding
whitespace. The same unchanged question receives the same ID across independent
reviews and checklist order changes. Keep dynamic page and sentence evidence in
the separate review-unit manifest rather than adding records to this canonical
question sequence.

## Evidence Envelope

Before final synthesis, declare the exact unique canonical checklist set. It
must include this generic checklist and every supplement selected by the
semantic judge. Record SHA-256 digests for the exact candidate, every
authoritative source, every canonical checklist, every completed evidence
artifact, and the review-unit manifest. Record expected and completed item
coverage for each checklist.

A changed candidate, authority, or canonical checklist invalidates prior
approval and item judgments. A digest match proves byte identity only. A fresh
review may use earlier structure, quotations, and citations as untrusted
drafting inputs, but it must recheck every current item and emit new complete
digest-bound evidence.

Run the mechanical validator from review-structured-artifact. Its valid
receipt confirms that submitted pairs exactly match the declared checklist set.
It also confirms checklist IDs, questions, fields, statuses, repository-local
references, review-unit manifest structure, digests, and declared coverage.
The receipt does not prove that the semantic judge selected every applicable
supplement or review unit. The receipt never approves semantics.

## Skill Workflow Questions

- Question: Does the review identify the target artifact path before scoring checklist items?
- Question: Does the review identify the input artifact paths or directives before scoring checklist items?
- Question: Does the review name review-checklist-structured.md as the generic base checklist?
- Question: Does the completed review checklist save next to the target using target-name.review-checklist-structured.md?
- Question: Does the checklist exist before findings are written?
- Question: Are findings derived from failed or questionable checklist items rather than independent opinion?
- Question: Do findings cite checklist item IDs and target locations?
- Question: Does every finding state a correction, authority, and impact?
- Question: Is severity based on practical impact instead of writing preference?

## Input Coverage Questions

- Question: Are all material input directives traced to target locations or marked as not applied?
- Question: Are missing directive applications marked as failures or open questions instead of ignored?
- Question: Does the target avoid contradicting stated input directives?
- Question: Are unsupported requirements or claims flagged with exact evidence gaps rather than plausible paraphrases labeled as quotations?

## Internal Logic Questions

- Question: Are concepts introduced before they are used?
- Question: Does the document follow a logical dependency order?
- Question: Does the document avoid material contradictions?
- Question: Are requirements distinguished from solution choices?
- Question: Are goals distinguished from features where relevant?

## Structured Design Scope Questions

- Question: When the target is a component or prompt-chain design, does it explain the workflow rather than only the final artifact contract?
- Question: Are skills treated as compact operational artifacts rather than the place where the whole component workflow is explained?
- Question: When the target is an architecture document, does it stay focused on system shape, boundaries, interactions, responsibilities, and major boundary-shaping technology choices?
- Question: When the target is a component design document, does it explain the chosen component or workflow without silently redesigning system boundaries?
- Question: Does the target avoid mixing architecture and component design concerns so heavily that decision scope becomes unclear?

## Writing And Section Model Questions

- In the review-unit manifest, record all three checks below for every prose sentence selected by the semantic judge. Apply the same checks to a table row or list item when it makes a complete claim or gives a complete instruction.
  - Needed: Does the sentence add information or an action that the document requires?
  - Clear: Does the sentence use familiar words and explain every necessary technical term?
  - Definite reference: When the sentence uses “the” before a common noun, has an earlier sentence introduced that specific instance?
- For each failed sentence check, quote the sentence, name the failed check, and state a direct correction.
- Question: Does the document use plain English, short sentences, and simple words?
- Question: Are jargon, buzzwords, and abstract phrasing avoided unless clearly needed?
- Question: Are technical terms defined once when first introduced?
- Question: Are vague words such as robust, seamless, optimize, leverage, and enhance removed or made specific?
- Question: Does the document stay concrete and actionable?
- Question: When relevant, does the document include finality, technical directives, constraints, definition of good, and test cases?
- Question: When the target is a component design document, are finality, technical directives, and definition of good kept distinct?
- Question: When the target is an architecture document, are system shape, boundaries and interactions, constraints, and definition of good kept distinct?

## Markdown And YAML Questions

- Question: When both markdown and YAML exist, does markdown remain the authority unless the user asked for YAML as primary?
- Question: Does the YAML preserve the markdown document's real section structure?
- Question: Do grouped items remain grouped rather than flattened into unrelated entries?
- Question: Are stable IDs preserved in YAML entries?
- Question: Does the YAML avoid generic type fields unless the task explicitly called for that style?

## Findings

Report findings first. Treat missing directive coverage, contradictions, unsupported claims, scope blur, section-model drift, unsupported exact quotations, and evidence-free pass assessments as review findings.

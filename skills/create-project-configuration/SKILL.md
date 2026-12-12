---
name: create-project-configuration
description: Use when creating or substantially rewriting the root PROJECT.yaml, including setup mode, Persistence, Commit, claim-helper selection, agent definitions, skill selection, generated guidance, and validation.
metadata:
  category: documentation-methodology
---

# Create Project Configuration

Create exactly one PROJECT.yaml at the root as the intermediate, reviewable intent log for agents, skills, workflows, routes and guidance. Do not create nested PROJECT.yaml files. For maintainer edits, treat them as requested configuration intent. Preserve valid edits exactly. For conflicts, report field, evidence, supported values, migration or question, and blocking constraint.

## Configure Project Agents And Skills

From existing AGENTS.md, READMEs, manifests, build files, source, tests, docs, wiki, procedures, backlog and worktree status, identify project family, tiers, technologies, runtime/data boundaries and documentation/verification commands. Read skills/route-documentation-work/assets/templates/project-template.yaml directly if staged or packaged, otherwise via skill_resource_load. Copy once if editing locally. Replace every TODO instruction with source-backed content.

For mcp-agent-ops procedures here, use the specified local fallback only when the tool is absent or its server cannot initialize or connect before dispatch. A structured finding, path, root, authorization, or input-policy rejection stands. Template fallback is the direct skill-relative file.

### Setup mode and delivery

Ask Setup mode first, default Basic.

| Choice | Basic | Advanced |
|---|---|---|
| Concurrent tasking | Set: No. Never show capacity. | Default No. Ask capacity only after Yes (default 3). |
| Persistence and Commit | Set: none and main-branch, without controls. | Ask independently, default file and main-branch. |
| Documentation | Ask whether to create the Wiki (default Yes). Record wiki or none. | Offer exactly wiki, specifications, both (default both). |
| Technology skill delivery | Set: by-reference. | Default by-reference. Inline requires explicit selection. |

Consume the effective core skill delivery mode as a setup input supplied by the active runtime or deployment boundary. Accept only `by-reference` or `inline`. Persist project_setup.core_skill_delivery mode and source. Use `active-runtime` or `deployment` respectively, allowing `installed-agent-metadata` for existing valid legacy configuration. Reject other values. Display the resolved mode as Set. Installation audits and deployed-mode changes belong outside setup.

### Documentation

Persist project_setup.documentation. Create selected empty roots with required placeholders, none for Basic none. Reserve reverse engineering, source-derived docs and independent review for later workflows.

For specifications or both, use bootstrap-project-documentation and organise-project-files to establish distinct durable Markdown architecture, HLD, and component-design categories and prefixes in docs/project-taxonomy.md or its project-named equivalent. Preserve a convention meeting those requirements. Otherwise seed docs/architecture/ARC-NNN-slug.md, docs/design/high-level/HLD-NNN-slug.md, and docs/design/components/CD-NNN-slug.md. Record architecture to HLD to component design as non-circular parent authority. Classify fixed structured output such as docs/architecture/architecture-design.yaml separately even in a shared directory.

Set documentation_mode.selected only for a later explicit documentation workflow, using hybrid-specifications-and-wiki for full hybrid bootstrap. For a legacy PROJECT.yaml missing it, infer hybrid-specifications-and-wiki only from both structured specification roots and docs/wiki or bootstrap-project-documentation establishing that hierarchy. Otherwise ask and persist the selection before downstream documentation work. Downstream agents use this record, never conversational context. An unsupported documentation mode is BLOCKED.

### Persistence and Commit

Keep workflow configuration selector-only. Always set workflow_selection.canonical_primary_branch to main, master, or UNSET, independently from Persistence and Commit. Verify an explicitly selected branch against repository evidence. Never derive it from Git, hosting, templates, plugins or tools. A missing canonical field is invalid in new configuration. UNSET blocks file-provider mutation.

Require both workflow_selection.persistence (file, github, gitlab, azure-devops, jira, none, UNSET) and workflow_selection.commit (main-branch, feature-branch, UNSET) mappings; record explicit UNSET rather than omitting a deferred decision. Validate the compatibility matrix. Do not infer either selector from repository files, remotes, hosting metadata, templates, installed plugins, or available tools. Under UNSET the pertinent agent asks before persistence or, for Commit, before implementation or publication. Azure DevOps and Jira route to matching create/manage placeholders that report BLOCKED without mutation. None forbids durable operations.

Apply source-backed, user-intended folder overrides independently to their respective selectors. Within each selector one exact folder pattern may appear only once. Reject equal and conflicting duplicates with indexed patterns and values. Preserve valid maintainer overrides.

Migrate legacy workflow_selection fields, retaining explicit canonical_primary_branch or adding UNSET:
- provider to persistence and completion to commit, preserving values.
- workitem to commit: simple-workitem to main-branch, feature-branch-workitem to feature-branch, UNSET unchanged.
- backlog to persistence: file-based-backlog to file, github-issues-backlog to github, none and UNSET unchanged.

Report exact paths for mixed canonical and legacy fields. Normalize only the exact legacy direct-main value in workflow_selection.commit or workflow_selection.completion (both including exact Commit folder overrides), or project_setup.commit to main-branch before validation and rendering. Reject other unsupported values, unrelated fields, and malformed structures.

### Agents, shared skills and extensions

Select reusable conceptual definitions justified by project evidence. Copy each definition's complete fixed and conditional skill metadata without flattening conditions. Each declares repositoryMutation and excludes the coordination implementation. Record source evidence or an open question for each choice, route, file contract, and command.

Use shared_agent_skills for ordered mappings of bundled skills applying to every Agent. Each mapping contains exactly skill and condition. Keep role-specific and folder-specific skills in their own scopes. For project file placement use organise-project-files with condition "when an Agent must choose or audit the location of a project file or directory".

Record project_skill_extensions as one ordered list of bundled identifiers or explicit registered non-bundled mappings. Such a mapping contains exactly skill, registration, availability, and catalog: registration must be registered, availability must be AVAILABLE, and catalog must identify the exposing runtime catalog. Use empty lists when appropriate.

Trim and lowercase both lists' identifiers before validating lowercase hyphenation. Use the normalized identifier for duplicate, unknown, availability, and ownership checks. Reject shared skills duplicating fixed or conditional role_agent_set skills. Reject an extension that duplicates any fixed or conditional skill in role_agent_set or any shared_agent_skills entry. Report every failure with exact indexed field and correction. Preserve valid order.

### Technology routing

As Project Configurator, inspect the technology skills actually exposed by the target runtime. Prefer skill_list plus detect_technology_skills bound to the complete active catalog. Pass the complete catalog to the fallback detector with repeated available-skill inputs. Record catalog source, revision or portable fallback identity, and detector runtime availability.

Show every candidate, source, owning-manifest/build evidence and conflict for user confirmation in either setup mode. Reject owning-manifest overreach when folder source, configuration, runner or responsibility belongs to another technology. Persist all candidate dispositions, ordered accepted skills, rejections and reasons, and explicit user confirmation. Require a non-empty auditable reference in project-defined format. Reject absent, blank, or boolean-only evidence.

Bind deterministic technology_skill_loadouts to folders with the confirmed evidence, dispositions, availability and exclusive conflicts. Record NO_VARIANT and a general-model-training fallback for scopes without a pertinent specialization. Keep a detected required-but-unavailable skill `BLOCKED`. Use only real repository-relative paths or valid globs. Prefer non-overlapping routes. Where overlap is necessary, record and render the same deterministic most-specific-pattern-wins rule.

For every subtree, record whether distinct technology, runtime, data, verification or skill needs warrant nested AGENTS.md. Use project-relative repository evidence and portable tool identifiers, versions, digests or declared variables. Never embed an absolute checkout, user-home, worktree, cache, or temporary-directory path in PROJECT.yaml.

### Resource coordination

Set resource_coordination to none or resource-claim. This required project-wide setting has no folder overrides. Report missing or unsupported selection. repositoryMutation belongs to conceptual agent definitions and does not select claim behavior. Route policy, interface and selected provider only through resource_coordination, outside role, extension and technology lists.

When resource-claim is selected, add resource_coordination.deadline_policy with resource_classes and resource_overrides. Preserve valid project values. New class defaults in seconds:

| Class | maximum_duration_seconds (>0) | cleanup_grace_seconds (≥0) |
|---|---:|---:|
| backlog-mutation | 600 | 120 |
| main-integration | 2700 | 600 |
| browser-server | 3600 | 600 |
| database-port | 1800 | 300 |
| live-model-evaluation | 14400 | 1800 |

An override identifies one resource ID, class, maximum and grace. The PROJECT.yaml field agent_claim_transport selects the claim helper. Verify resource-claim availability and every resource-claim-helper operation, result and deadline field in the target runtime. Select exactly one verified provider: command requires Python and resource-claim-helper-command, mcp requires resource-claim-helper-mcp. Record AVAILABLE or UNAVAILABLE with verification evidence. Treat a missing definition, skill, helper operation, or helper field as BLOCKED. With neither helper available, report BLOCKED. For none omit agent_claim_transport and deadline_policy.

For resource-claim add exact anchored `/.worktrees/` and `/.agent-ops/resource-claim/` entries to the root .gitignore. These are ignored linked-checkout and helper-owned operational state beneath the primary worktree. Never derive .worktrees from a linked checkout. Use portable paths in guidance.

## Render Project Guidance

Validate PROJECT.yaml before running scripts/render-agents-technology-skills.py against it. Create the planned root and nested AGENTS.md. Generated workflow guidance references selected skills by name, showing the explicit canonical branch, independent defaults/overrides, and selected create, manage, and completion skills as references only. Keep provider lifecycle and delivery procedures out of configuration and guidance.

Generated AGENTS.md references resource-claim and includes only the selected claim helper's instructions when enabled. Mention primary-root ignored .worktrees state. For resource-claim, include only the selected claim helper. For none, include no claim skill, helper, procedure, or evidence. Do not copy claim rules, suggest alternate helpers or require worktrees.

Render folder technology skills separately from role lists, referenced by default or inline only under the explicit Advanced choice. Ordinary agents consume the routing without rerunning detection. Render root-only Shared Agent Skills as references with each load condition. Put the ordered, reference-only Project Skill Extensions section at the end of root AGENTS.md. Do not copy the section to nested AGENTS.md files; this restriction applies to both lists.

For Claude Code create a thin CLAUDE.md importing each colocated AGENTS.md. Keep guidance steady-state. Mark absent sources, tests, commands or definitions "Not yet identified". Keep proprietary validation notes inside the target repository. Use fictitious names, synthetic paths and generic behavior in customer-safe examples. External transmission of private, sensitive, proprietary, PII or company-internal material requires explicit user authorization.

## Verify Project Configuration

1. Run verify_yaml on the created or materially rewritten root PROJECT.yaml and resolve its findings. Then run verify-documentation-page on that same file. Local YAML check is the connection/unavailability fallback described above. Resolve findings and unintended TODOs. Search for POSIX and Windows user-home paths.
2. Check selectors, migrations, confirmations, taxonomy, ownership, availability and maintainer edits against evidence. Verify one root PROJECT.yaml and every planned guidance file and import.
3. Run setup-time detection on representative folders in every tier. Compare actual routes, exposures, explicit fallbacks, precedence and generated guidance with the validated plan. Verify selector references, shared conditions, ordered root-only sections, and bridge imports without duplicated bodies.
4. For resource-claim check that AGENTS.md references resource-claim and includes only the selected helper provider. Check both root ignore entries with Git probes beneath their directories, and verify the primary-root guidance. For none verify the absence of claim content.
5. Run project wiki status and lint when docs/wiki exists and the plan references its pages. Run the target build when code, imports, generated artifacts or project metadata changed.

# Spec — Portable facet evaluator reference fixtures

- **Sprint** — 27, sortie A2
- **Depends on** — ManicPixie's pure evaluator and synthetic fixture inputs
- **Parallel work** — [A1 ingress and identity](SPEC-Sortie-1-ingress-identity.md)
- **Requirements** — VF-01, VF-02, and VF-05 in the [PRD](PRD-vector-facets.md)

## Scope

Build a small, reproducible TypeScript fixture runner for the portable facet compiler and bounded relationship evaluator. Its expected outputs become the Python port's reference in A4. Kryten's speaker scoping, eligibility, and wall-clock decay are evaluated separately in C2.

## Requirements and design

Use versioned JSON inputs and expected outputs, with fixed IDs, ordered pack installs, explicit state, and fixed trigger inputs. Exercise the existing exports from ManicPixie's `src/core/state-vector/composition.ts`, `pack-validation.ts`, and `relationships.ts`. Invoke the real compiler and evaluator in an isolated runner without Electron, SQLite, or model calls.

| Fixture | Expected distinction |
| --- | --- |
| Blank profile | No active facets or generated interactions. |
| Pinned bundle versions | Installing another pack version does not change the resolved earlier installation. |
| Waiting link and restoration | A required target that is absent leaves the link waiting. Installing the target restores availability and permits the bounded effect. |
| Any rule with optional condition | With available conditions enabled, an installed alternative can fire while another is missing. A missing required target still waits. |
| Caps and ordering | Multiple rules exercise per-rule, per-target, and maximum-pass behavior with stable contribution order. |
| Override precedence | A character-owned override wins over the installed pack rule. Reverting exposes the pinned pack definition. |

Record the fixture schema version, reference revision, case ID, input, expected definitions and availability, committed vector, and rule contributions. Compare identifiers, enum values, order, dispositions, and cap flags exactly. Use a provisional absolute tolerance of `1e-9` for finite numeric outputs, and confirm it against the exported precision before the Python comparison. Reject NaN and infinity.

## Implementation plan

1. Add compact invented bundles with explicit IDs and versions under the ManicPixie test fixture tree. Reuse the repository's headless test/build harness where feasible.
2. Export deterministic resolved definitions, applicable diagnostics, relationship decisions, and committed values. Exclude timestamps or random IDs that are not part of the evaluator output under test.
3. Run the exporter twice and compare canonical output. Freeze the fixture inputs and expected outputs in A2. Use them from A4 without generating expected outcomes from the Python port.
4. Add a manifest that states which semantics the portable core covers. Give C2 a separate plan for bot/user scope and elapsed-time tests.

## Verification and acceptance

- [ ] All six cases pass under the real TypeScript compile and evaluate entry points, with expected disposition and contribution details.
- [ ] Repeated execution yields identical canonical output using only synthetic fixtures. The runner works without an Electron window, model, or profile.
- [ ] The fixture manifest documents numeric tolerance, ordered fields, schema version, and reference revision.
- [ ] The fixture format captures enough data for A4 to report a mismatch by case, rule, and field.

## Rollout and documentation

Check in example invocation and regeneration instructions with the fixtures. Changes to portable semantics update the reference and increment a fixture or evaluator contract version with an explanation of the affected cases.

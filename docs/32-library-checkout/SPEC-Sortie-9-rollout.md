# Sortie 9: Merge tested revisions, deploy and production read/quote/cancel/status validation

## 1. Overview
Merge tested revisions, deploy and production read/quote/cancel/status validation. Target 2?6 hours; split further if necessary.

## 2. Scope and Boundaries
Implement the corresponding PRD slice. Preserve backward compatibility and single-channel ownership.

## 3. Requirements
Follow the contracts and security requirements in PRD-library-checkout.md. No production spending in tests.

## 4. Design
Keep the change within its owning service; use KrytenClient for NATS and Gateway for HTTP.

## 5. Implementation Steps
Inspect existing interfaces, implement additive behavior, document contracts and configuration, then test failure paths.

## 6. Testing
Use meaningful behavior tests including relevant unauthorized/retry/failure cases; run the repository's four required gates.

## 7. Acceptance Criteria
The slice's documented behavior passes tests and has a reviewable commit with no secrets or unrelated edits.

## 8. Risks and Mitigations
Currency and queue races require durable guards. Unknown side-effect outcomes remain pending, never guessed successful or blindly retried.

## 9. Rollout and Rollback
Ship disabled until dependent slices pass acceptance. Preserve forward migrations; disable the feature before reverting code.

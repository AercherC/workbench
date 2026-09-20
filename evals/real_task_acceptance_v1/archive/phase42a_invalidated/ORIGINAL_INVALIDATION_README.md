# Phase 4.2A baseline — INVALIDATED

Reason:
Window B did not bind the prepared workspace to the KamaClaude Session/tool runtime.
The Agent ran from the KamaClaude author repository and could access benchmark assets.

Confirmed leakage:

- E02
- E05

The old traces remain as regression evidence. Their Agent capability metrics must not be
used for comparison. The minimum evidence is preserved in the original result directories:
the initial repository listing, oracle/hidden-test reads, and the workspace seed mutation.

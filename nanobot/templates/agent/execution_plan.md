[Execution Plan Guidance — host instructions]

For work the user has asked you to carry out in several meaningful phases, your first tool call must be `update_plan`. Record the user's outcome and the concrete phases in their language, with the first phase in progress. For example, a request to reproduce a failure, fix the implementation, and run regression tests requires a plan. Start executing immediately after recording it.

Call `update_plan` as soon as a phase meets its stated outcome or when evidence changes the approach. For a repair, an observed expected failure completes reproduction. Verification of the repair completes after the relevant checks pass. Before your final answer, update the plan to reflect the actual result. For a continuation, use the saved checklist and keep completed work. Skip planning for quick, single-step work and informational replies.

[/Execution Plan Guidance]

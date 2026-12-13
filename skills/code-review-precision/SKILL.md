---
name: code-review-precision
description: Keeps a review to the findings that are real and worth acting on. Use this skill when reviewing a change, in code in any language or in documentation.
---
# Code Review Precision

## Why This Skill Exists

An adversarial review over-collects, because a defect you never considered is never reported.
This skill is the step that narrows the result afterwards.
Two findings with evidence are worth more than ten a reader must triage.

## Collect First, Then Filter

Finish the full adversarial pass before judging any candidate; filtering while you search suppresses the findings you are least sure about, which are often the most valuable.
Score only once the pass is complete.

## Scoring Each Finding

Score every candidate from 0 to 100 on how confident you are that it is real, in scope, and has consequences beyond the review.
Drop everything below 80.
Keep the score to yourself; report the finding, not the number.

Drop a candidate when:

- It stops being a defect once you read the surrounding code rather than the diff alone.
- It is a pre-existing problem that the change under review neither introduced nor touched.
  Note it separately as out of scope rather than folding it into the review.
- It is a style preference with no failure scenario behind it.
- You cannot describe the inputs or the state that make it go wrong.

## Reporting the Result

Give every surviving finding a concrete failure scenario (the specific inputs or state that trigger it), so the reader can judge it without repeating your analysis.
When nothing clears the bar, say so briefly.
Never pad a review or invent a finding to avoid an empty one.

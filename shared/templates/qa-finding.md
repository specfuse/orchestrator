<!--
QA finding inbox file. v0.1 (#302).

Written by the QA agent under `/inbox/qa-finding/<plan-file>-<finding_id>.md` in the
orchestration repo (`<plan-file>`: the qa_authoring feature ID with `/` replaced by `-`,
as for test plans) when reading the implementation against the spec while authoring a
test plan finds a defect: behavior the spec requires that the code does not implement,
or implements differently. It is the authoring-time sibling of `qa-regression-issue.md`,
which records a test that failed when RUN. One file per finding.

The QA agent never files a finding as an issue on the component repo, never mints a
feature, and never sets a disposition. The PM routes the file (skill `qa-inbox-routing`)
and writes the disposition fields at the bottom of the front matter. Until it does, the
file is open and holds the initiative's `in_progress -> done` (`specfuse pm inbox`).

Fill in every placeholder and delete these HTML comments before writing.
-->

---
correlation_id_feature: <INIT-YYYY-NNNN>
found_by: <INIT-YYYY-NNNN/FNN of the qa_authoring feature>
finding_id: <rf-N, unique among this plan's findings>
severity: <high | medium | low>
target_repo: <owner/repo whose code holds the defect>
spec_ref: <path#pointer in the product specs repo, e.g. product/openapi.yaml#/paths/~1widgets/post>
evidence:
  - <path:line in target_repo at the commit read>
commit_sha: <40-char SHA of target_repo that was read>
related_test_ids: [<test_id in the plan that will fail because of it, if any>]
# Written by the PM, never by QA (docs/qa-inbox.md):
# disposition: feature | deferred | rejected
# feature: <FNN>                                   # with disposition: feature
# answer_ref: <INIT-YYYY-NNNN#needs_human/<id>>    # with deferred or rejected
---

## Finding

<!-- One paragraph: what the spec requires and what the code does instead. Facts only. -->

<finding>

## Spec

<!-- The requirement, quoted from `spec_ref`. -->

<quote>

## Evidence

<!-- Each `evidence` location with the few lines that show the defect, at `commit_sha`. -->

- <path:line> — <what it shows>

## Impact

<!-- Who or what is affected and why `severity` is what it is. -->

<impact>

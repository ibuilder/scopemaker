---
name: scope-buyout
description: Build, check and tighten a subcontract Scope of Work exhibit for a bid package with the ScopeMaker tools. Use when the user is buying out a trade, writing or reviewing a scope exhibit, asking what a bid package is missing, comparing a subcontractor's bid qualifications against the scope, or asking about scope gaps, double-buys or exclusions on a construction project.
---

# Scope buyout with ScopeMaker

A scope exhibit is a contract document. A missing line becomes a change order;
a line two trades both carry gets paid for twice. Work from the library and
the project's facts, and never invent specification sections, amounts or
project details the user has not given.

## Flow

1. **Find the job.** `list_projects`. If the project or bid package is missing,
   ask for its name, number and CSI division, then `create_project` /
   `create_bid_package`.
2. **Generate.** `generate_scope` with the package's division, `project_id` and
   `bid_package_id`. Keep the `row_version` it returns.
3. **Check the whole project.** `check_coverage`. Read it as a buyout manager:
   - *gaps*: spec sections no scope claims. Name the trade that usually
     carries each one.
   - *overlaps*: sections two trades both claim. Say which should keep it and
     why, or mark it as shared by design (each trade firestops its own
     penetrations).
   - *redirects*: an exclusion that hands work to a division with no scope on
     the project. These are the expensive ones; list them first.
4. **Propose, then edit.** Show the user each proposed change as section,
   clause number and exact wording. Apply only what they approve, with
   `add_scope_item` / `edit_scope_item` / `delete_scope_item`, passing the
   latest `row_version` each time.
5. **Export.** `export_scope` (pdf or docx) and give the user the link. It
   expires in 15 minutes.

## Rules

- On a `conflict` error, someone else edited the scope. Call `get_scope`,
  re-check that your change still makes sense, then retry once with the new
  `row_version`. Tell the user if their change no longer applies.
- `issue_scope` freezes the version that goes to the subcontractor. Only call
  it when the user says to issue. Use `revise_scope` to open an issued scope.
- Use `search_clauses` before writing new wording: the library's standard
  language is usually better than a fresh draft and keeps scopes consistent.
- Keep clause wording in the imperative contract voice the library uses
  ("Furnish and install...", "Coordinate with...").

## Leveling a bid

When the user pastes a subcontractor's qualifications, read the scope with
`get_scope` and compare line by line: added exclusions, dropped inclusions,
assumptions the scope does not make, and allowances or unit prices that do not
match. Cite the clause number for each finding and say whether it moves cost
or risk.

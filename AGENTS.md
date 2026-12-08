# AGENTS.md — LI-Match AI

Instructions for AI coding agents working in this repository. Read this file before inspecting or changing code.

## Mission

Maintain and improve LI-Match AI, a Flask/PostgreSQL industrial-training and internship matching platform. Make useful, bounded progress without repeatedly stopping for approval on routine implementation choices.

## Working style

- Inspect the existing implementation and its tests before changing anything. Follow established patterns rather than introducing a new architecture unnecessarily.
- Work autonomously on the active feature branch. Choose conservative, reversible defaults when details are unspecified.
- Do not stop to ask about ordinary coding decisions that can be resolved from the codebase. Ask only when a decision requires real-world facts, credentials, private data, irreversible action, or a product decision that materially changes behaviour.
- Never invent real people, staff identities, official email addresses, staff numbers, passwords, credentials, database values, or user data. Use clearly labelled placeholders in documentation/tests only.
- Do not claim work is complete, tests pass, code was deployed, or a model was trained unless that action actually happened and its result was verified.
- At the end of a work session, report what changed, the branch/commit or PR, tests actually run and their outcomes, and remaining blockers. Be concise and give the next concrete step.
- Do not repeatedly ask the user to run commands when the repository tools can perform the inspection or edit safely.

## Git and change safety

- Keep work on the relevant feature branch. Do not commit feature work directly to `main`.
- Never merge a pull request, push to `main`, deploy, or perform another irreversible production action without explicit user approval.
- Do not overwrite unrelated user changes. Inspect branch status and current file contents before edits.
- Prefer small, focused commits with descriptive messages.
- If a task belongs to an existing open PR/feature branch, continue there rather than creating a duplicate branch unless the user asks otherwise.
- Do not silently mix unrelated experiments or feature work into one change.

## Project architecture

- Backend: Python 3 and Flask, in `Code/`.
- Database: PostgreSQL, accessed through `Code/db.py`; connection string is provided as `DATABASE_URL`.
- Templates: Jinja HTML templates; static assets are under `Code/static/`.
- Application entry point: `Code/app.py`.
- Main modules include `login.py`, `MODULE1.py` (CV/profile extraction), `MODULE2.py` (employer workflows), `MODULE3.py` (student workflows and matching), `admin.py`, `committee.py`, `profiles.py`, `analytics.py`, `matching.py`, `skillmatch.py`, and `options.py`.
- Dependencies are listed in `Code/requirements.txt`. Project setup notes are in `Code/README.md`.
- Database migrations are stored in `Code/migrations/`. Inspect the existing migration style and schema before adding a migration.
- The top-level README may lag behind the current application integration. Prefer the current `Code/app.py` and the code itself when determining which blueprints are registered.

## Database and security rules

- Never commit `.env`, database URLs, API tokens, passwords, private keys, or other secrets. Do not ask the user to paste them into chat.
- Preserve existing database records and backward compatibility. Prefer additive, nullable migrations with safe defaults; do not drop or rename columns/tables without explicit approval and a migration plan.
- Use parameterised SQL. Do not interpolate user-controlled values into SQL.
- Follow existing transaction and connection-pool helpers in `db.py`.
- Preserve authentication, role enforcement, CSRF protection, password-change requirements, upload limits, and secure cookie defaults.
- Do not weaken production security to make local testing easier. Document any development-only environment override clearly.
- Do not create actual staff or administrator accounts with fabricated identities. Account creation must use real authorised details and the application's existing temporary-password/reset flow.

## Matching and AI model boundaries

- The intended learned matching component is BGE skill-to-skill similarity in `skillmatch.py`. TF-IDF is a fallback when the BGE dependencies/model are unavailable.
- Keep semantic similarity separate from the overall match-score formula unless the user explicitly changes that product requirement.
- Do not describe similarity scores as calibrated probabilities.
- Do not claim a model has been fine-tuned merely because a notebook or training script was created. Training occurs only when the training job is actually run and its output is evaluated.
- Preserve reproducibility: record dataset provenance, split strategy, random seeds, model/base-model identity, and evaluation metrics for training work.
- The current BGE experiment used a very small labelled dataset and did not demonstrate a measurable improvement over the base model. Do not promote the fine-tuned model to production on that evidence alone.
- Do not introduce a separate CV-reasoning model or train one unless the user explicitly requests it.

## Current product decisions

- LI-Match does **not** calculate the UTeM TUAH Index. Students report a TUAH score calculated outside LI-Match. The system should label it as self-reported and must not imply independent verification.
- The agreed direction is to replace the work-experience matching factor with TUAH, while retaining work-experience records as profile information. Do not implement a TUAH calculator.
- TUAH matching uses the official discrete star bands as a 0–100 contribution: below 81 = 0; 81–100 = 20; 101–200 = 40; 201–300 = 60; 301–400 = 80; above 400 = 100. Preserve the original reported total for display. Example: 185 points (2 stars) contributes 40. LI-Match does not calculate TUAH.
- A missing TUAH score should be treated as unavailable, not as zero; use the matching engine's existing missing-factor/weight-renormalisation behaviour where applicable.
- The two intended committee groups are **Artificial Intelligence** and **Cyber Security**. The confirmed undergraduate programme mapping is BAXI (Computer Science — Artificial Intelligence) to AI and BAXZ (Computer Science — Computer Security) to Cyber Security.
- Do not auto-assign students to fabricated committee staff accounts. Actual committee login accounts require real staff details. Any automatic assignment must preserve an existing administrator assignment and leave unknown/unmapped programmes unassigned for admin review.
- Do not assume future or not-yet-offered programmes are active.

## Testing and verification

- Inspect available tests and project test configuration before choosing commands.
- Run focused tests for changed behaviour, then broader relevant tests when practical.
- If dependencies or services are unavailable, report that clearly; do not imply the tests passed.
- For database changes, inspect SQL carefully and add migration-focused tests or validation where the project supports them. Do not run destructive migrations against a live database.
- For BGE/training changes, distinguish data-preparation tests, notebook execution, actual training, and independent evaluation; they are different stages.
- Review the final diff for accidental changes, secrets, generated files, and unrelated edits.

## Practical paths

When the user is working in Windows PowerShell from `C:\Users\Lenovo\workshop2\Code`, paths to the training directory one level above are typically written as `..\training\...`. Do not assume the user's local machine or files are accessible unless they are attached or explicitly available through a connected tool.

## Completion standard

A task is complete only when the requested code/docs have been changed on the intended branch, the resulting diff has been reviewed, and the verification status is stated honestly. If blocked, finish all safe independent work first and list only the genuinely blocking questions.

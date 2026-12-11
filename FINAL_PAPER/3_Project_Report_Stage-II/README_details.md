# Credifyer — Project Stage-II (final) Report

- `Credifyer_Stage-II_Report.pdf` — the compiled report (162 pages), in the college format.
- `Credifyer_Stage-II_Report.docx` — editable Word version (161 pages in Word). INDEX, List of Figures and List of
  Tables are Word fields (right-click → *Update Field* → *Update entire table* after editing).
- `Credifyer_Stage-II_Report_latex_source.zip` — complete LaTeX source. Build in `report/` with `bash build.sh`
  (pdflatex + bibtex + pdflatex x2) or upload the zip to Overleaf.
- `Credifyer_Stage-II_Report.word_check.pdf` — Word's own export, a visual check only.

## What is new compared with Stage I
Chapters 1–8 of Stage I are kept (Chapter 8's "Planned Test Cases" is now the "Test Plan"). Added:
- **Chapter 9, Results and Performance Evaluation** (sections 9.1–9.12): experiments E1–E8 on the first release,
  a verdict for each check, every weakness found with its remedy, and the re-measurement after the remedies
  ("round 3"). Every number is read from a saved result file (`report/assets/results_macros.tex` for the first
  release, `results_macros_round3.tex` for the remedied code); none is typed by hand.
- **Chapter 10, Deployment and User Manual**: installation, configuration, running, deployment on a college server,
  a manual with screenshots, how to read a report, maintenance and troubleshooting.
- **Chapter 11, Conclusion**, with lessons learned and future scope.
- **Annexures**: A, the research paper (11 pages, included); B, the plagiarism report (blank university table plus
  the team's local n-gram checks); C, the log book.

## Honest notes (read before submitting)
- The remedies are **implemented** on the git branch `fix/paper-experiment-findings` of the Credifyer repository
  (128 unit tests pass there, from `03_experiments/round3/ROUND3_SUMMARY.md`) and re-measured **offline**: E1
  extraction (saved OCR text), E4 integrity, the name-agreement gate (controlled emulation with stand-in sites) and
  the HTML-parser failure. **Not re-measured**: OCR, E2 and E6 (live network runs), E5 forensics, E3, E7. The paper
  keeps the first-release numbers and was not changed.
- The first release does not detect the two tampered sample files; the screenshots show this, and the chapters say so.
  Remaining weaknesses (forensics near chance, narrator prompt injection, cache keyed by name, SSRF guard, a hash printed
  on a certificate is only marked "unverifiable" and a trusted hash is not yet supplied by the pipeline) are listed as open.
- Screenshots were taken from the first release with the language model not running (reports written by the template).
- Deployment steps beyond the repository (web server, service account, firewall, backups) are recommendations and
  were not tested on a college server.
- Annexure B: the university plagiarism-report rows (tool, percentage, date) are blank for the team; local n-gram
  dates are the save dates of the `overlap_round*.md` files.

## Blanks to fill in
Student names, PRNs and the guide are filled in (11 Dec 2026). Still blank: `\hodname`, `\deanname`, `\deantitle` in `report/main.tex` (see `../10_college_report/README.md`), the "Member" column of the team table in Chapter 6 (who owns which area), and the plagiarism percentages in Annexure B.

## Rebuild the Word version
From this folder: `python -X utf8 ..\..\_tools\report_tex_to_docx_v2.py report Credifyer_Stage-II_Report.docx report\assets\SandipUniversity_emblem.png`
then `powershell -ExecutionPolicy Bypass -File ..\..\_tools\update_docx_fields.ps1 Credifyer_Stage-II_Report.docx`.

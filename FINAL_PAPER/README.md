# Credifyer — final documents

Project: **Credifyer — an evidence-based system for verifying certificates and credentials**
Team: *(student names to be filled in)* · Guide: Prof. Pradeep Patil
Department of Computer Science and Engineering, Sandip University, Nashik

```
FINAL_PAPER/
├── 1_Research_Paper/
│   ├── Credifyer_IEEE_paper_v2.pdf                 ← IEEE conference format, 11 pages
│   ├── Credifyer_IEEE_paper_v2.docx                ← editable Word version (single column, 15 pages)
│   ├── Credifyer_IEEE_paper_v2_latex_source.zip    ← upload to Overleaf or build locally
│   └── submission_documents/  cover_letter.md, ai_disclosure.md, data_availability.md
├── 2_Project_Report_Stage-I/
│   ├── Credifyer_Stage-I_Report.pdf  (94 pages)  .docx (97 pages in Word)  _latex_source.zip
│   └── README_details.md
├── 3_Project_Report_Stage-II/
│   ├── Credifyer_Stage-II_Report.pdf (162 pages) .docx (161 pages in Word)  _latex_source.zip
│   └── README_details.md                          ← what is new compared with Stage I
└── 4_Project_Log_Book/
    ├── Credifyer_Project_Log_Book.docx / .pdf     ← weekly log, 3 Aug – 10 Dec 2026 (19 weeks)
    └── README_details.md                          ← READ FIRST: yellow entries are drafts to correct
```

## Still to be supplied by the team (nothing was invented)
1. **Student names, PRNs, e-mail addresses**; HoD and Dean names. In the reports: macros at the top of
   `report/main.tex` (`\studentA..D`, `\prnA..D`, `\hodname`, `\deanname`) or type over the blank lines in Word. In the
   paper: the author block in `main.tex` (red TODO).
2. Paper: venue name (cover letter), release URL and release plan, confirmation of the AI-disclosure statement
   (red TODOs in the paper), the university's plagiarism report (Annexure B of Stage II has a blank table).
3. Log book: check and correct every yellow (draft) entry, then get the guide's signatures.

## What the documents claim (and do not)
- The paper and Stage I describe the **first release** (commit `e27f1be`) with its measured weaknesses. Stage II
  adds the results chapter, the deployment chapter and the manual, and **re-measures** the fixes made on the branch
  `fix/paper-experiment-findings` (offline: extraction, integrity, name-agreement gate, parser failure). Live-network
  experiments (E2, E6), forensics (E5) and the narration check (E7) were **not** re-run; the reports say so.
- The two tampered sample files are not detected by the first release; this is stated, not hidden.

## Where everything comes from
Research record in `E:\Reaserch_Paper_work\Credifyer_Certificate_Verification`: experiments `03_experiments/`
(round 3 in `03_experiments/round3/`), drafts `04_drafts/v2/`, reviews `06_review_log/`, report sources
`10_college_report/`, `11_stage2_report/`, `12_log_book/`, work log `PROGRESS.md`.
Regenerate this folder with `python -X utf8 09_submission_package/make_final_package.py`.

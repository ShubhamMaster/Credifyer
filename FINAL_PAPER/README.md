# Credifyer — final documents

Project: **Credifyer — an evidence-based system for verifying certificates and credentials**
Team: Harshita Shukla (PRN 230105131303), Sahil Patil (230105131308), Miriyala Ajay (230105131281), Anjar Maniyar (230105131314) · Guide: Dr. Amarsinh Varpe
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
├── 5_Project_Presentation/
│   └── Credifyer_Project_Presentation.pptx / .pdf  ← 17 slides with speaker notes
└── 4_Project_Log_Book/
    ├── Credifyer_Project_Log_Book.docx / .pdf     ← weekly log, 3 Aug – 10 Dec 2026 (19 weeks)
    └── README_details.md                          ← READ FIRST: yellow entries are drafts to correct
```

## Presentation
17 slides (about 20 minutes) with speaker notes; slide 1 shows the team and guide. Rebuild with `python -X utf8 13_presentation/build_deck.py`.

## Still to be supplied by the team (nothing was invented)
1. **Done 11 Dec 2026:** student names, PRNs, e-mail addresses and the guide (Dr. Amarsinh Varpe) are entered in the paper (author block; the guide is
   the fifth author - remove him if he is not to be an author), both reports, the log book, the presentation and the poster.
   **Still blank:** HoD and Dean names (macros `\hodname`, `\deanname` in `report/main.tex`, or type over the lines in Word) and the "Member" column
   of the team table in Chapter 6 (which student owns which area).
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


## Poster and demo video (added 11 Dec 2026)
- `6_Project_Poster/` - `Credifyer_Project_Poster.docx` (editable), `Credifyer_Project_Poster_A3.pdf` (the Sandip University A3 Stage-I poster template, one page) and `Credifyer_Project_Poster_A2.pdf` (the same page scaled to A2 for printing). Fill in the placeholders (names / PRNs / guide where shown, signatures, date) in the DOCX and re-export; `README.md` there lists where each fact comes from.
- `7_Demo_Video/` - `Credifyer_Demo_Video.mp4` (about 1 minute, narrated, recorded by running the project from its source code), the narration text, `make_demo.py` to re-record, screenshots and a `README.md` with what the video shows and does not show.


## Phase-I presentation in the "GroupID-Project Presentation" format (added 11 Dec 2026)
`5_Project_Presentation/Credifyer_Project_Phase-I_Presentation.pptx` (editable, 15 slides with speaker notes on slides 3-14) and `.pdf`. It follows the university's GroupID template
(title, outline, abstract, problem and objectives, literature review, methodology, architecture, tools, implementation and screenshots, results, challenges,
future enhancements, conclusion, references, Q&A). Fill in on slide 1 and the footer: the group ID (`CSE-____`), the presentation date, and any `________` PRNs / names. Source and build files: `13_presentation_groupid/`.

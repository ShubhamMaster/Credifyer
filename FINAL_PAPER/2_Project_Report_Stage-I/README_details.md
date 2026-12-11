# Credifyer — Project Stage-I Report

- `Credifyer_Stage-I_Report.pdf` — the compiled report (94 pages), in the format of the college Stage-I template
  (`template_original/`), with the **Sandip University emblem** instead of the template's institute logo.
- `Credifyer_Stage-I_Report.docx` — the same report as an editable Word document (97 pages in Word: Times New
  Roman 12 pt, the template's margins, header with short title and page number, footer with the department).
- `Credifyer_Stage-I_Report_latex_source.zip` — complete LaTeX source (`report/main.tex`, `report/parts/*.tex`,
  `report/references.bib`, `report/assets/`). Build in `report/` with `bash build.sh`
  (pdflatex + bibtex + pdflatex x2), or upload the zip to Overleaf.
- `Credifyer_Stage-I_Report.word_check.pdf` — Word's own PDF export of the .docx, kept only as a visual check.

## Blanks to fill in (all at the top of `report/main.tex`)

| Macro | Currently | Replace with |
|---|---|---|
| `\studentA` … `\studentD` | filled 11 Dec 2026 (Harshita Shukla, Sahil Patil, Miriyala Ajay, Anjar Maniyar) | add "Mr./Ms." if the college format wants it |
| `\prnA` … `\prnD` | filled 11 Dec 2026 (230105131303, 230105131308, 230105131281, 230105131314) | - |
| `\hodname` | blank line | Head of Department's name |
| `\deanname`, `\deantitle` | blank line, "Dean" | Dean/Director name and exact title |
| `\degree`, `\branch` | Bachelor of Technology, Computer Science and Engineering | as per your programme |
| `\school` | School of Engineering and Technology | exact school name if different |
| `\guidename` | Dr. Amarsinh Varpe (filled 11 Dec 2026) | - |

Student names, PRNs and the guide were supplied by the team on 11 Dec 2026 and entered; HoD and Dean are still blank.
The team-structure table (Chapter 6) has a blank "Member" column for the team to fill in.

## Logo
`report/assets/SandipUniversity_emblem.png` is the Sandip University lion emblem, with "SANDIP UNIVERSITY" typeset
beneath it. If the department provides a high-resolution official logo, replace the file and keep the name.

## Sources of content
- Chapters describe the implemented system (first release, commit `e27f1be` of the Credifyer repository): FastAPI
  back end, React front end, SQLite, six checks, rule-based verdict, narrator with guardrail.
- Diagrams (Chapter 5) are drawn in TikZ from the actual code and database schema (4 tables).
- KLOC (Chapter 6) is counted from the code by `tools/count_loc.py`; COCOMO effort is computed from it.
- Screenshots (Section 8.4) were captured from the running first release on a throw-away demo database with
  `tools/capture_screens.mjs` (headless browser); names on screen are fictional. `report/assets/screens/capture_info.json`
  records the commit, time and which components were unavailable on the capture machine (the pages say so).
- All test results (Chapter 8) come from `03_experiments/` (same numbers as the research paper). They describe
  the first release; the fixes made afterwards on a separate branch are measured in the Stage-II report.
- References are the DOI-verified bibliography of the research paper plus the cited Civora Nexus pages.

## Word version
- Title page, certificate, acknowledgement and abstract are native Word paragraphs; the INDEX, List of Figures and
  List of Tables are Word fields with real page numbers (after editing, right-click them and choose *Update Field*
  → *Update entire table*). Diagrams are high-resolution images rendered from the LaTeX diagrams; tables are
  editable Word tables. Blanks appear as `____________`.
- Regenerate after editing the LaTeX source (from this folder):
  `python -X utf8 ..\..\_tools\report_tex_to_docx_v2.py report Credifyer_Stage-I_Report.docx report\assets\SandipUniversity_emblem.png`
  then `powershell -ExecutionPolicy Bypass -File ..\..\_tools\update_docx_fields.ps1 Credifyer_Stage-I_Report.docx`
  (uses Microsoft Word to fill the page numbers). Intermediate files are in `docx_build/`.
- The LaTeX PDF and the Word file have the same content; page numbers differ slightly (94 vs 97 pages).

## Honest notes
- Test and result chapters report that the first release does **not** detect the tampered samples and that two
  components (the learned forensic model, live web search) were unavailable on the evaluation machine.
- Chapter 4 quotes 105 passing tests from the run on this project; a static count of `def test_` finds fewer because
  of parametrised tests.

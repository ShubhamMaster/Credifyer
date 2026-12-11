# Credifyer project poster (Sandip University A3, Project Stage I)

Files: `Credifyer_Project_Poster.docx` (editable), `_A3.pdf`, `_A2.pdf` (A3 scaled to A2), `_preview.png`,
`content.json` (all text), `screenshots_item.json` (the two screenshots, already included in box 08),
`assets/` (architecture.png drawn by `assets/draw_architecture.py`; two cropped demo screenshots).
Rebuild (run inside this folder, image paths are relative):
`python -X utf8 E:\Reaserch_Paper_work\_tools\make_poster.py content.json . Credifyer_Project_Poster`
The poster must stay on ONE page (body 11 pt, the minimum); the page is nearly full, so adding text spills the footer.
To drop the screenshots, delete the `{"imgs": ...}` item from `s08` in content.json.

## Where each fact comes from
- 01-03: Stage-I report ch. 3 (problem definition, objectives) and the paper abstract.
- 04: Stage-I report ch. 2.2 (gaps), paper intro (survey of about 50 works, keyword-driven, not systematic).
- 05, 06: paper Section III and Stage-I Fig. 5.2 (pipeline); the diagram is redrawn for legibility.
- 07: Stage-I Table 7.2 (tools and versions).
- 08: paper abstract and Section V: 28.6% / 15.8% field recovery, forensic AUC 0.504 (re-saved control vs tampered),
  issuer check 20.0% (D5) / 55.0% (D5x, no web search), end to end 57.5% false rejection / 21.7% false acceptance.
  The "25.0% if the forensic check cannot veto" result (Table VIII) is not on the poster for lack of space.
  Screenshots: `FINAL_PAPER/7_Demo_Video/screenshots/` (screenshot_2 and _3, cropped to the verdict card).
- 09: Stage-I Fig. 6.1 Gantt (weeks 0-24). The report gives weeks only, so months are derived from week 0 = 3 Aug 2026
  (the log book start). Progress line: log book / PROGRESS.md (commits 23 Sep, experiments Oct, review 9-10 Dec).
  Note: the log book's pre-23-Sep entries are drafts, so check this box against what the team really did.
- 10: paper references [16] (MFAN), [7] (Rustemi), [25] (Mladenov).
- Guide: Stage-I report. Domain: log book project-details page. Co-guide: none in any document.

## To fill in / decide
- Co-guide if any, signatures, date. (Team names, PRNs and the guide were filled in on 11 Dec 2026.)
- Confirm the month mapping in box 09 and the domain wording.

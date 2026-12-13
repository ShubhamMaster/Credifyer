# Credifyer — Project Log Book (3 Aug – 10 Dec 2026)

- `Credifyer_Project_Log_Book.docx` is the editable log book. It has:
  - a cover page (team, PRN and signature columns, guide);
  - a project details page;
  - a weekly progress log of 19 weeks, with columns for the guide's remarks and signature;
  - a certificate for the guide and the HoD.
- `Credifyer_Project_Log_Book.pdf` is the same log book exported from Word (5 pages).

## Before printing: check the yellow entries
**Yellow text is a draft, not a record.** Nothing on this computer records what the team did before
**23 September 2026** (the first commits in the project repository). The entries for weeks 1–7 and 9–10
(August to mid-October), the later weeks, and the planned review and submission lines (9–10 Dec) were therefore
written from the project plan in the Stage-I report (Chapter 6).

For each yellow entry:
1. Correct it to what the team actually did that week: meetings with the guide, synopsis submission, topic
   approval and so on.
2. Remove the highlight (Home → Text Highlight Color → No Color).

Also delete the yellow note on page 2.

Text without highlight comes from dated records:
- the project repository's commits of 23 Sep 2026;
- the research-paper work log (`../PROGRESS.md`): 15, 16 and 17 Oct and 8 Dec 2026.

The student names, PRNs and the guide (Dr. Amarsinh Varpe) were filled in on 11 Dec 2026. The guide's remarks, the HoD's name and the signatures are left blank, to be written by hand.

Rebuild with `python -X utf8 12_log_book/make_log_book.py`. Rebuilding overwrites any edits made in Word, so edit
the entries in the script (`WEEKS`) if you want to rebuild; `STUDENTS`, `PRNS` and `GUIDE` there hold the names.

## Blank Word copy + reference PDF (updated 13 Dec 2026)
- `Credifyer_Project_Log_Book.docx` is now the **blank** log book: cover, project details, week numbers and dates are printed; the **Work carried out**, **Guide's remarks** and **Guide's signature** columns are empty with extra row height. Print it and write the entries by hand.
- `Credifyer_Project_Log_Book.pdf` is the **reference copy**: it has the drafted weekly entries (yellow = drafted from the plan, check against what the team really did) and an *Instructions for the team* block on page 2.
- The filled, editable Word version is kept in `E:\Reaserch_Paper_work\<project>\12_log_book\` (the build script there still produces the filled version).

# Credifyer demo video

`Credifyer_Demo_Video.mp4` (about 58 s, 1280x720, H.264 + AAC, Windows SAPI voice "Zira") is a screen recording of the
real Credifyer web app, run from the checked-out working tree of
`E:\Final Year Projects\Anjar Maniyar\Credifyer` (branch `main`, clean; no source file and no git state was changed).
`Credifyer_Demo_Video.narration.txt` holds the voice-over with start times. Nothing on screen is mocked.

## What the video shows
1. Title card (4 s).
2. Verify page: the sample `samples/genuine-infosys.png` is uploaded (visible cursor, file chooser, "Start verification"),
   the progress view runs (reading document, extracting text, fields, organisation, role, consistency, integrity,
   forensics, report).
3. Result: "Likely authentic", 90/100, then the "What was checked" list with its sources: OCR extraction, organisation
   found via infosys.com and Wikidata, domain age, TLS, mail records, role plausibility (a warning is shown), date
   consistency, integrity signals (insufficient: the sample carries no signature/QR/hash, so it is not "verified"),
   image forensics (ELA, copy-move, noise residual, JPEG ghost: clean).
4. `samples/unknown-organisation.png` (fictitious "Zentherix Global Institute of Applied Sciences"): verdict
   "Inconclusive", 88/100, because the issuer could not be confirmed (the website found at the guessed domain names itself
   differently, and Wikidata has no entry).
5. Closing card (4 s). Key idea narrated: the verdict is computed by rule-based checks over an evidence record; the
   language model only writes the report prose.

## How the app was started (ports chosen to avoid clashes)
Backend (project's own `.venv`, its own declared requirements; settings given as environment variables so the project's
`.env` and `credifyer.db` were not used or modified):
```
cd backend
set DATABASE_URL=sqlite+aiosqlite:///<work>/demo.db  STORAGE_DIR=<work>/store UPLOAD_DIR=<work>/store/uploads CACHE_DIR=<work>/store/cache
set CORS_ORIGINS=http://localhost:5101,http://127.0.0.1:5101
set FIRST_ADMIN_EMAIL=demo@example.com  FIRST_ADMIN_PASSWORD=DemoPass-Credifyer-2026   (local test account, demo database only)
set ORG_TOTAL_BUDGET_SECONDS=12        (README's documented default cap on organisation lookups; keeps the video short)
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8101
```
Frontend: `cd frontend && set VITE_PORT=5101 && set VITE_API_TARGET=http://127.0.0.1:8101 && npx vite --host 127.0.0.1 --port 5101`.
(`_work/start_backend.sh` was the helper used; `_work` may have been deleted.)

## Re-running
Start both servers as above, then `python -X utf8 make_demo.py` (`--shots` or `--video` for one part). It logs in through
the API, deletes previous demo verifications (otherwise the app answers a repeated file from its duplicate shortcut),
records the video with the toolkit `E:\Reaserch_Paper_work\_tools\demo_video.py` and takes the screenshots.
Run times of the checks depend on the network and machine; the video length varies a few seconds between runs.

## Limits and things to know
- Offline/fallback modes in effect (shown in the app's own yellow banner and report note): no Ollama, so the report is the
  deterministic template (the verdict is unaffected by design); no PyTorch/MFAN weights, so image forensics uses the
  classical methods only. No API keys were used.
- Organisation verification used the live internet (Wikidata, DNS, RDAP, TLS, web). In the recorded run the keyless
  web-search discovery was unavailable for the fictitious issuer and the app said so; "inconclusive" is what the app
  returned. A repeated issuer is served from the app's cache ("verified previously; cached result reused" appears in the report).
- Not shown: login/registration, history page, Evidence/Document tabs, PDF input, `samples/inconsistent-dates.png`.
- Honest finding not in the video: `samples/tampered-infosys.jpg` was scored "Likely authentic" (94/100) in this checkout.
  OCR could not read the issuing organisation or the role from it (flagged "Not found"), so those checks were
  "insufficient evidence" and the classical forensics found nothing. The video therefore does not claim that the
  tampered sample is detected.
- Screenshots (1280x720) in `screenshots/`: dashboard with history, "Likely authentic" verdict, "Inconclusive" verdict,
  the "What was checked" list with sources, and the upload page.
- The demo account/database lives only in `_work` (temporary).

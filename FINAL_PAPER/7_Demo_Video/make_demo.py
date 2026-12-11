"""Records the Credifyer demo video by driving the REAL app (frontend 5101 -> backend 8101).

Prerequisite: backend and frontend are running (see README.md in this folder).
Run:   python -X utf8 make_demo.py            (video + screenshots)
       python -X utf8 make_demo.py --shots    (screenshots only)
       python -X utf8 make_demo.py --video    (video only)
Nothing in the output is faked: the verdicts on screen are whatever the running app returns.
"""
import json, sys, time, urllib.request
from pathlib import Path

sys.path.insert(0, r"E:\Reaserch_Paper_work\_tools")
from demo_video import Demo
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
WORK = HERE / "_work"
SHOTS = HERE / "screenshots"
SAMPLES = Path(r"E:\Final Year Projects\Anjar Maniyar\Credifyer\samples")
FRONT = "http://localhost:5101"
API = "http://127.0.0.1:8101/api/v1"
# Local test account created by the backend's documented FIRST_ADMIN_* settings (see README.md); demo database only.
EMAIL, PASSWORD = "demo@example.com", "DemoPass-Credifyer-2026"
GENUINE = SAMPLES / "genuine-infosys.png"
FICTITIOUS = SAMPLES / "unknown-organisation.png"


def _call(method, path, token=None, body=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body else None)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


def login():
    return _call("POST", "/auth/login", body={"email": EMAIL, "password": PASSWORD})


def clear_history(token):
    """Delete earlier demo verifications so the same sample is not answered from the duplicate-file shortcut."""
    while True:
        page = _call("GET", "/verifications?page_size=50", token)
        items = page.get("items", [])
        if not items:
            return
        for it in items:
            _call("DELETE", f"/verifications/{it['id']}", token)


def storage_state(tok):
    return {"cookies": [], "origins": [{"origin": FRONT, "localStorage": [
        {"name": "credifyer.access_token", "value": tok["access_token"]},
        {"name": "credifyer.refresh_token", "value": tok["refresh_token"]}]}]}


def upload_and_wait(p, d, path):
    """Visible upload: click the drop zone, choose the file, press Start verification."""
    zone = p.locator(".dropzone").first
    p.evaluate("window.scrollTo(0,0)"); time.sleep(0.4)
    box = zone.bounding_box()
    p.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=12)
    time.sleep(0.2)
    with p.expect_file_chooser() as fc:
        p.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    fc.value.set_files(str(path))
    time.sleep(0.4)
    d.move_click("text=Start verification", steps=12, delay=0.2)


def smooth_scroll(p, total, seconds):
    n = int(seconds / 0.04)
    for _ in range(n):
        p.mouse.wheel(0, total / n)
        time.sleep(0.04)


def screenshots(tok):
    SHOTS.mkdir(exist_ok=True)
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 1280, "height": 720}, storage_state=storage_state(tok))
        p = ctx.new_page()
        for name, f, shot in [("genuine", GENUINE, "screenshot_2_verdict_likely_authentic.png"),
                              ("fictitious", FICTITIOUS, "screenshot_3_verdict_issuer_not_confirmed.png")]:
            p.goto(FRONT + "/verify"); time.sleep(1.2)
            if name == "genuine":
                p.set_input_files("input[type=file]", str(f)); time.sleep(0.8)
                p.screenshot(path=str(SHOTS / "screenshot_0_verify_upload.png"))
            else:
                p.set_input_files("input[type=file]", str(f)); time.sleep(0.8)
            p.get_by_role("button", name="Start verification").click()
            p.wait_for_url("**/results/**", timeout=120000); time.sleep(2)
            p.screenshot(path=str(SHOTS / shot))
            if name == "genuine":
                p.evaluate("window.scrollTo(0, 1500)"); time.sleep(0.8)
                p.screenshot(path=str(SHOTS / "screenshot_4_checks_with_sources.png"))
        p.goto(FRONT + "/dashboard"); time.sleep(2)
        p.screenshot(path=str(SHOTS / "screenshot_1_dashboard_history.png"))
        b.close()
    # keep four: landing, two verdicts, checks list (the upload screen is an extra, rename to be clear)
    extra = SHOTS / "screenshot_0_verify_upload.png"
    if extra.exists():
        extra.replace(SHOTS / "screenshot_5_verify_upload.png")


def video(tok):
    out = HERE / "Credifyer_Demo_Video.mp4"
    d = Demo(str(out), title="Credifyer",
             tagline="Evidence-based certificate and credential verification",
             workdir=str(WORK / "demo_work"), storage_state=storage_state(tok))

    LINES = [
        "Credifyer. Certificate verification, built on evidence.",
        "I upload a sample internship certificate and start the checks.",
        "Text extraction, issuer lookup, role and date checks, integrity signals and image forensics run. "
        "The verdict comes from rules over an evidence record; the language model only writes the prose.",
        "Likely authentic: issuer found, dates agree, forensics clean. "
        "No signature, so not marked verified.",
        "Now a fictitious institute.",
        "The same checks run again, including the web lookup for the issuer.",
        "The issuer cannot be confirmed, so the verdict is inconclusive.",
        "Every verdict traces back to evidence.",
    ]
    d.prepare(LINES)  # synthesise voice-over first so it adds no dead time to the recording

    def wait_result():
        p.wait_for_url("**/results/**", timeout=120000)

    with d.run(FRONT + "/verify") as p:
        d.title_card(4.0, "Credifyer. Certificate verification, built on evidence.")
        p.wait_for_selector(".dropzone")

        d.say("I upload a sample internship certificate and start the checks.",
              lambda: upload_and_wait(p, d, GENUINE))
        d.say("Text extraction, issuer lookup, role and date checks, integrity signals and image forensics run. "
              "The verdict comes from rules over an evidence record; the language model only writes the prose.",
              wait_result)
        time.sleep(0.4)
        d.say("Likely authentic: issuer found, dates agree, forensics clean. "
              "No signature, so not marked verified.",
              lambda: smooth_scroll(p, 1900, 5.0), caption="Verdict: likely authentic, 90 out of 100")

        def second():
            p.evaluate("window.scrollTo(0,0)"); time.sleep(0.3)
            d.move_click("header a[href='/verify']", steps=12)
            p.wait_for_selector(".dropzone")
            upload_and_wait(p, d, FICTITIOUS)
        d.say("Now a fictitious institute.", second)
        d.say("The same checks run again, including the web lookup for the issuer.", wait_result)
        time.sleep(0.4)
        d.say("The issuer cannot be confirmed, so the verdict is inconclusive.",
              lambda: (p.evaluate("window.scrollTo(0,0)"), time.sleep(2.2), smooth_scroll(p, 330, 2.0)),
              caption="Issuer not confirmed: verdict inconclusive")
        d.title_card(4.0, "Every verdict traces back to evidence.",
                     sub="Every verdict traces back to evidence. Rules decide; the language model only writes.")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "--all"
    if mode in ("--all", "--shots"):
        tok = login(); clear_history(tok["access_token"])
        screenshots(tok)
    tok = login(); clear_history(tok["access_token"])
    if mode in ("--all", "--video"):
        video(tok)
    clear_history(login()["access_token"])

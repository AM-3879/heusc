import os
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from heusc.settings import registry, store
import heusc.web.app as web

# keep the developer's real config and safety state untouched
tmpdir = Path(tempfile.mkdtemp())
os.environ["HEUSC_AUDIT_PATH"] = str(tmpdir / "audit.log")
os.environ["HEUSC_KILL_SWITCH_FILE"] = str(tmpdir / "kill.flag")
os.environ["HEUSC_TRANSCRIPT_PATH"] = str(tmpdir / "transcript.jsonl")
os.environ["HEUSC_PANE_PATH"] = str(tmpdir / "pane.json")
os.environ["HEUSC_CONTEXT_PATH"] = str(tmpdir / "context.json")
os.environ["HEUSC_MEMORY_DB"] = str(tmpdir / "memory.db")
os.environ["HEUSC_SETUP_PATH"] = str(tmpdir / "setup.json")
# Treat setup as already complete so GET / returns the shell in tests.
(tmpdir / "setup.json").write_text('{"done": true}', encoding="utf-8")
tmp = tmpdir / "config.toml"
store.CONFIG_FILE = tmp

client = TestClient(web.app)

r = client.get("/")
assert r.status_code == 200, r.status_code
assert "HEUSC" in r.text and "composer" in r.text
print("GET /            ->", r.status_code, f"({len(r.text)} bytes) shell")

hw = client.get("/api/hardware")
assert hw.status_code == 200
print("GET /api/hardware->", hw.status_code, hw.json())

cfg = client.get("/api/config")
assert cfg.status_code == 200
data = cfg.json()
print("GET /api/config  ->", cfg.status_code, "keys:", len(data["values"]))
print("  detected:", data["hardware"]["cpu"][:48], "|", data["hardware"]["ram_gb"], "GB")

# Simulate a full browser submission using the resolved values.
form = {}
for s in registry.SETTINGS:
    val = data["values"][s.key]
    if s.type == "bool":
        if val:
            form[s.key] = "on"
    else:
        form[s.key] = str(val)

r = client.post("/save", data=form, follow_redirects=False)
assert r.status_code == 303, r.status_code
print("POST /save       ->", r.status_code)

after = client.get("/api/config").json()
custom = {k for k, v in after["sources"].items() if v == "custom"}
assert not custom, f"unexpected pinned values: {custom}"
print("  no overrides pinned after unchanged submit:", not custom)

# Pin one value.
form["ui.port"] = "9876"
r = client.post("/save", data=form, follow_redirects=False)
assert r.status_code == 303
after = client.get("/api/config").json()
assert after["values"]["ui.port"] == 9876, after["values"]["ui.port"]
assert after["sources"]["ui.port"] == "custom", after["sources"]["ui.port"]
print("  pinned ui.port=9876 ->", after["sources"]["ui.port"])

# Reset it.
r = client.post("/reset/ui.port", follow_redirects=False)
assert r.status_code == 303
after = client.get("/api/config").json()
assert after["sources"]["ui.port"] != "custom"
print("  reset ui.port    ->", after["sources"]["ui.port"])

# Reset all.
client.post("/reset-all", follow_redirects=False)
after = client.get("/api/config").json()
assert not any(v == "custom" for v in after["sources"].values())
print("  reset all        -> clean")

# ------------------------------------------------------------------ safety
s = client.get("/api/safety")
assert s.status_code == 200
assert s.json()["engaged"] is False, s.json()
print("GET /api/safety  ->", s.status_code, "engaged:", s.json()["engaged"])

r = client.post("/safety/kill", follow_redirects=False)
assert r.status_code == 303
assert client.get("/api/safety").json()["engaged"] is True
page = client.get("/").text
assert "Kill switch engaged" in page
print("POST /safety/kill-> engaged, banner shown")

audit = client.get("/api/audit").json()
assert any(e["action"] == "kill_switch" for e in audit["entries"]), audit
print("GET /api/audit   ->", len(audit["entries"]), "entries")

r = client.post("/safety/resume", follow_redirects=False)
assert r.status_code == 303
assert client.get("/api/safety").json()["engaged"] is False
print("POST /safety/resume-> released")

# ------------------------------------------------------------------ shell
a = client.post("/say", data={"text": "what time is it"}, follow_redirects=False)
assert a.status_code == 303
page = client.get("/").text
assert "msg user" in page and "msg bot" in page
print("POST /say (ask)  -> answer bubble")

r = client.post("/say", data={"text": "/plan lock the door"}, follow_redirects=False)
assert r.status_code == 303
page = client.get("/").text
assert "home_lock_door" in page
print("POST /say (/plan)-> plan bubble")

r = client.post("/say", data={"text": "/audit"}, follow_redirects=False)
assert r.status_code == 303 and "kill_switch" in client.get("/").text
print("POST /say (/audit)-> audit note")

r = client.post("/say", data={"text": "what is my ip"}, follow_redirects=False)
assert r.status_code == 303
print("POST /say (rules)-> offline answer")

sh = client.get("/api/shell")
assert sh.status_code == 200 and len(sh.json()["entries"]) >= 6, sh.json()
print("GET /api/shell   ->", len(sh.json()["entries"]), "entries")

r = client.post("/shell/clear", follow_redirects=False)
assert r.status_code == 303
assert client.get("/api/shell").json()["entries"] == []
print("POST /shell/clear-> transcript empty")

# ------------------------------------------------------------------ apps
note = tmpdir / "notes.txt"
note.write_text("HEUSC pane test\nsecond line\n", encoding="utf-8")

r = client.post("/say", data={"text": "/apps"}, follow_redirects=False)
assert r.status_code == 303 and "Files" in client.get("/").text
print("POST /say (/apps)-> registry listed")

r = client.post("/say", data={"text": f"/open {note}"}, follow_redirects=False)
assert r.status_code == 303
page = client.get("/").text
assert "pane" in page and "HEUSC pane test" in page
print("POST /say (/open)-> pane rendered")

r = client.post("/pane/summarize", data={"source": str(note), "focus": ""}, follow_redirects=False)
assert r.status_code == 303 and "HEUSC pane test" in client.get("/").text
print("POST /pane/summarize -> extractive summary")

r = client.post("/say", data={"text": "/term curl --version"}, follow_redirects=False)
assert r.status_code == 303 and "terminal" in client.get("/").text
print("POST /say (/term)-> terminal pane")

# follow-ups: no target named twice
r = client.post("/say", data={"text": f"/open {note}"}, follow_redirects=False)
assert r.status_code == 303
r = client.post("/say", data={"text": "summarize it"}, follow_redirects=False)
assert r.status_code == 303 and "HEUSC pane test" in client.get("/").text
print("POST /say (summarize it)-> resolved against the open pane")

r = client.post("/say", data={"text": "what does it say about pane"}, follow_redirects=False)
assert r.status_code == 303 and "HEUSC pane test" in client.get("/").text
print("POST /say (what does it say)-> answered from the pane")

r = client.post("/say", data={"text": "/context"}, follow_redirects=False)
assert r.status_code == 303 and "Active pane" in client.get("/").text
print("POST /say (/context)-> focus listed")

r = client.post("/say", data={"text": "/memory"}, follow_redirects=False)
assert r.status_code == 303 and "memory" in client.get("/").text.lower()
print("POST /say (/memory)-> memory view")

r = client.post("/say", data={"text": f"/split {note}"}, follow_redirects=False)
assert r.status_code == 303 and "panes count-2" in client.get("/").text
print("POST /say (/split)-> two panes")
r = client.post("/pane/focus", data={"index": 1}, follow_redirects=False)
assert r.status_code == 303
r = client.post("/pane/close", data={"index": 2}, follow_redirects=False)
assert r.status_code == 303 and "panes count-2" not in client.get("/").text
print("POST /pane/focus + /pane/close-> back to one")

r = client.post("/pane/close", follow_redirects=False)
assert r.status_code == 303 and 'class="pane"' not in client.get("/").text
print("POST /pane/close-> pane closed")

# ------------------------------------------------------------------ config
c = client.get("/config")
assert c.status_code == 200 and "Save preferences" in c.text
assert "brain-form" not in c.text
print("GET /config      ->", c.status_code, f"({len(c.text)} bytes) settings")

b = client.get("/api/brain")
assert b.status_code == 200 and "router" in b.json(), b.json()
print("GET /api/brain   ->", b.json()["choice"] or "rules")

# ------------------------------------------------------------------ boot
boot = client.get("/boot")
assert boot.status_code == 200
for needle in (
    "boot-halo",
    "--word-dx",
    "--word-scale",
    "window.innerHeight * 0.486",
    "/?arrive=1",
    "classList.add('fading')",
    "heusc-wordmark",
):
    assert needle in boot.text, needle
boot_css = client.get("/static/boot.css").text
assert "halo-bloom" in boot_css and "body.fading" in boot_css
print("GET /boot        -> one-screen wordmark + hand-off")

arrive = client.get("/?arrive=1")
assert arrive.status_code == 200
body_tag = arrive.text.split("<body", 1)[1].split(">", 1)[0]
assert "booted" in body_tag, body_tag
for needle in ("orb-arrive 1100ms", "mark-in 900ms", ".ai-orb::before", "orb-wordmark"):
    assert needle in arrive.text, needle
print("GET /?arrive=1   -> desktop orb blooms in")

# The orb reacts to the microphone; recognition is a deliberate tap.
for needle in ("getUserMedia", "createAnalyser", "getByteTimeDomainData", "--level", "api/voice/hear"):
    assert needle in arrive.text, needle
print("voice            -> mic-reactive orb + tap-to-speak")

mark = "M351.098175,480.990173"
for path in ("/boot", "/", "/setup"):
    assert mark in client.get(path).text, path
print("wordmark         -> same on splash, orb and setup")

voice = client.post("/api/voice/hear", content=b"not-a-wav")
assert voice.status_code == 200 and voice.json()["ok"] is False
print("POST /api/voice/hear -> degrades without an STT backend")

print("SMOKE_OK")

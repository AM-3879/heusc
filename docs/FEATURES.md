# HEUSC — Full Feature Catalog

> **Scope:** everything **you own or are authorized to control** — your devices,
> your accounts, your home, your network. This is the real, buildable version of
> "ctOS for one person."
>
> **Not in scope, ever:** other people's devices or accounts, city/utility
> infrastructure, bypassing authentication, surveillance of people without
> consent, malware. "Control anything" means "anything with an API or a UI that
> is *yours*."

Status legend: ✅ built · 🟡 building next · ⬜ planned

---

## 0. Core (the spine)

| Feature | What it does | Status |
|---|---|---|
| Config plane | Every knob, editable in a UI, spec-aware defaults | ✅ |
| Model router | Send easy work to the local model, hard work to the cloud | ✅ |
| Planner | Break a goal into steps, execute, verify | ✅ |
| Skill library | Deterministic actions that skip the LLM entirely | ⬜ |
| Event bus | One place where triggers, tasks and results flow | ⬜ |
| Memory | Episodic / semantic / procedural; shell recalls past actions (`/memory`) and records executed plans | ✅ |
| Audit log | Every action, timestamped, immutable | ✅ |
| Kill switch | Halt everything, instantly | ✅ |

> The router, planner and executor live in `heusc/brain.py`. Voice commands the
> rule router does not understand fall through to the same brain. With no model
> reachable, planning falls back to deterministic rules, so the system still
> works offline.

## 1. Eyes — perception

| Feature | What it perceives | How |
|---|---|---|
| Screen reading | Every window, the UI tree, text | AT-SPI / UI Automation / Accessibility |
| OCR | Text inside images, PDFs, canvas apps | Tesseract / PaddleOCR |
| Screenshots | Pixel fallback when the tree is empty | OS capture APIs |
| Microphone | Wake word, voice commands, transcription | Wake phrase + SpeechRecognition / Vosk |
| Camera | Presence, QR/barcodes, documents, gestures | OpenCV / webcam |
| Clipboard | What you copied, so it can act on it | OS clipboard |
| Notifications | System events as triggers | Desktop / phone notification APIs |
| Filesystem watch | New downloads, changed files | inotify / watchdog |
| Network discovery | Devices on *your* LAN | ARP / mDNS / nmap (own net) |
| Calendar / mail / messages | Context for planning | Provider APIs |
| Location | Where your phone is | Phone GPS via companion |
| Sensors | Battery, thermals, motion, light | OS / phone sensors |

## 2. Hands — the PC

| Feature | What it controls | How |
|---|---|---|
| Shell | Commands, scripts, package manager | Allowlisted subprocess |
| GUI automation | Clicks, typing, window focus/move | xdotool / ydotool / pyautogui |
| Browser | Navigate, fill forms, scrape, download | Playwright |
| App control | Launch, focus, close | Desktop entries / WM |
| Files | Create, move, rename, delete, search | OS filesystem |
| System settings | Volume, brightness, Wi-Fi, power, DND | OS APIs / dbus |
| Media | Play/pause/skip, output device | Player APIs / MPRIS |
| Clipboard | Read/write | OS clipboard |
| Capture | Screenshot, screen recording | OS capture |
| Processes | List, kill, prioritize | psutil |
| Scheduling | Cron, startup, timers | systemd / cron |
| Notifications | Raise alerts to you | Desktop notifications |

## 3. Hands — the phone (companion node)

| Feature | What it controls | How |
|---|---|---|
| Intents | Call, SMS, alarm, navigate, share, open app | Android intents |
| UI automation | Tap, type, swipe any app | Accessibility service |
| Notifications | Read and react | Notification listener |
| Camera / mic | Use the phone as sensor | App permissions |
| Files | Read/write app-accessible files | ADB / Shizuku |
| Settings | Wi-Fi, BT, DND, brightness | ADB / accessibility |
| Location | GPS, geofences | App permissions |
| Screen | Mirror / capture | MediaProjection / ADB |

## 4. Home — your IoT

| Feature | What it controls | How |
|---|---|---|
| Lights | On/off, color, scenes | Home Assistant / Matter / Zigbee |
| Plugs & switches | Power to anything | Smart plugs |
| Thermostat | Temperature, schedules | HA / vendor API |
| Locks | Lock/unlock (with confirmation) | Smart lock API |
| Blinds | Position | HA covers |
| TV & speakers | Power, input, volume, cast | Cast / HA |
| Vacuum | Start, dock, zones | Vendor API |
| Sensors | Motion, door, temp, humidity, air | HA |
| Cameras | View *your* cameras | HA / RTSP |
| Energy | Usage, cost, anomalies | Smart meter / plugs |
| Presence | Who's home | Phone Wi-Fi / BLE / HA |

## 5. Network — yours

| Feature | What it controls | How |
|---|---|---|
| Router | Device list, bandwidth, reboot, rules | Router API / OpenWrt |
| DNS filtering | Block ads/trackers network-wide | Pi-hole / AdGuard |
| VPN | Route traffic, connect/disconnect | WireGuard |
| Firewall | Rules on your own network | nftables / router |
| Wake-on-LAN | Power on your machines | WOL packet |
| NAS / files | Share, sync, backup | Samba / Syncthing |
| Backups | Scheduled, versioned | restic / borg |
| Uptime | Alert if a service dies | Monitors |
| Domains / certs | Your own DNS + TLS | Provider APIs |

## 6. Accounts & comms — yours

| Feature | What it does | How |
|---|---|---|
| Email | Triage, summarize, draft, send | IMAP / Gmail / Graph API |
| Calendar | Read, create, move, find slots | CalDAV / provider API |
| Messages | Read, draft, send on your accounts | Provider APIs |
| Contacts | Look up, enrich | OS / provider |
| Notes & tasks | Capture, organize, complete | Local DB / Notion / Todoist |
| Cloud storage | Upload, download, organize | Provider API |
| Passwords | Use your vault *without exposing secrets* | Vault API, never in prompt |
| Subscriptions | Track bills, renewals, free trials | Email parsing + reminders |

## 7. Media

| Feature | What it does |
|---|---|
| Music | Play, queue, skip, volume, "play X" |
| Video | Play, cast, resume |
| Podcasts | Queue, summarize episodes |
| Downloads | Fetch, organize, dedupe |
| Photo library | Search by content, dedupe, tag, albums |
| Read aloud | Turn any text into speech |

## 8. Files & knowledge

| Feature | What it does |
|---|---|
| Full index | Everything on disk, searchable |
| Semantic search | "the PDF about the lease" |
| Summarize | Long docs → short answer |
| Convert | Format, OCR, transcribe |
| Organize | Rename, sort, dedupe by rule |
| Backup / version | Restore any file to any date |

## 9. Proactivity — acts without being asked

| Trigger | Example |
|---|---|
| Schedule (cron) | Morning briefing, weekly review |
| Email arrives | Summarize, flag urgent, draft reply |
| File changes | "New invoice → log it" |
| Notification | "Package arriving → leave in 10 min" |
| Geofence | "Leaving home → lock doors, arm cameras" |
| Presence | "First one home → lights + AC" |
| Threshold | "Disk 90% → clean caches" |
| Anomaly | "New login from unknown device" |
| Time-based | "Free trial ends in 3 days → cancel?" |

## 10. Security & privacy — defensive only

| Feature | What it does |
|---|---|
| Permission gates | Confirm destructive / financial / irreversible |
| Secrets isolation | Keys never enter the model context |
| App denylist | Agent cannot address banking / 2FA |
| Audit log | Full replay of what it did |
| Kill switch | One hotkey stops everything |
| Sandbox / VM | Risky work in a disposable environment |
| Snapshots | Roll back before dangerous actions |
| Encrypted storage | At-rest encryption for memory + config |
| Device monitoring | Alert on suspicious activity on *your* devices |

> **Built so far** (`heusc/safety.py`): permission gates, app denylist, audit
> log, and a persisted kill switch. Sandboxing, snapshots, encrypted storage and
> device monitoring are still planned.

## 11. Interface

| Surface | Status |
|---|---|
| Intent surface (chat shell at `/`) | ✅ transcript, plan cards, confirmations |
| Apps as panes (files / browser / terminal) | ✅ PDF + Playwright optional |
| Focus + follow-ups ("summarize it", "section 7", `/context`) | ✅ |
| Layout (two panes, split/focus, brain can open beside) | ✅ in the shell; compositor later |
| Manual control panel (kill switch, config, audit, memory) | ✅ opens from `/manual`, "open manual control", or the `manual` plan action |
| Web control plane (`/config`) | ✅ |
| CLI | ✅ |
| Voice (wake word + TTS) | ✅ (optional STT/TTS deps) |
| Phone companion | 🟡 bridge + triggers built · Android APK **coming soon** |
| Notifications | 🟡 (proactivity actions + log) |
| API / webhooks | ✅ (config + shell + safety) / ⬜ (actions) |
| Hotkeys | 🟡 (kill switch; needs `keyboard`) |
| Kiosk session (AI *is* the OS) | ✅ bootable image recipe (`deploy/image/`) |
| Boot experience (Plymouth splash → setup → AI orb) | ✅ assets + wiring (build on Linux) |
| First-boot setup (language, AI name, voice style, safety) | ✅ answers persist to config and drive UI/prompt/speech |

---

## "Watch Dogs, but legal" — the mapping

| Game trope | Your real version |
|---|---|
| ctOS | Your home server dashboard |
| Hack a camera | View *your own* cameras |
| Traffic lights | Your smart lights + focus mode |
| Blackout | DND + lock screen + mute |
| Profile a target | Search *your own* files/notes |
| Trace a device | Find *your* lost phone/laptop |
| Drain an ATM | ❌ not a thing, not happening |
| Hack a stranger's phone | ❌ no |
| City power grid | ❌ no |

---

## Build order (fast mode)

1. **Eyes + Hands (PC)** — see the screen, run allowlisted actions. → *next*
2. **Memory** — so it stops forgetting.
3. **Phone node** — the companion for on-the-go control.
4. **Home + Network** — the ctOS feel.
5. **Proactivity** — triggers and routines.
6. **Voice** — talk to it.
7. **Safety hardening** — before it ever gets root.

---

## Non-goals (hard no)

- Unauthorized access to other people's devices, accounts, or data
- Infrastructure: traffic systems, power grids, ATMs, emergency services
- Bypassing authentication or DRM
- Surveillance of people without consent
- Malware, persistence on others' systems, or evasion of security tools

"Full control" means full control **of your own world.** That's already more than
enough to build something terrifyingly cool.

"""Apps as panes - the tool registry and the pane the shell can show.

Instead of launching named programs, the shell summons a *capability* and shows
its result in one side pane. That is the Phase 3 inversion:

    "open the lease and summarize section 4"
        -> files app reads it
        -> browser app fetches a page
        -> terminal app runs an allowlisted command
        -> the pane displays the result

Everything here is dependency-light: HTML is fetched with ``requests`` and
stripped with the stdlib parser; PDFs use ``pypdf`` only if installed; Playwright
is optional and only used for JS-heavy pages.

Every capability goes through :mod:`heusc.safety` before it touches disk or
network, and the pane state is persisted so it survives a page reload.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

MAX_READ_CHARS = 200_000
MAX_PANE_CHARS = 12_000
MAX_SUMMARY_INPUT = 6_000
MAX_SCREENSHOT_BYTES = 450_000


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class App:
    id: str
    title: str
    description: str
    actions: tuple[str, ...]
    requirement: str = ""  # optional Python module that unlocks extra behaviour

    def available(self) -> bool:
        if not self.requirement:
            return True
        return module_available(self.requirement)


APP_LIST: tuple[App, ...] = (
    App(
        "files",
        "Files",
        "Open a local file in the pane: text, markdown, code, PDF.",
        ("open", "summarize", "read"),
    ),
    App(
        "browser",
        "Browser",
        "Fetch a web page and show its readable text.",
        ("open", "summarize"),
        requirement="requests",
    ),
    App(
        "terminal",
        "Terminal",
        "Run one allowlisted command and show its output in the pane.",
        ("run",),
    ),
)


def module_available(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:  # noqa: BLE001
        return False


def registry() -> List[Dict[str, Any]]:
    return [
        {
            "id": app.id,
            "title": app.title,
            "description": app.description,
            "actions": list(app.actions),
            "available": app.available(),
        }
        for app in APP_LIST
    ]


def layout() -> Dict[str, Any]:
    """Pane layout for the shell view: panes plus the focused index."""
    from . import panes

    state = panes.load()
    return {
        "panes": state["panes"],
        "focus": state["focus"],
        "count": len(state["panes"]),
        "max": panes.MAX_PANES,
    }


# --------------------------------------------------------------------------- #
# Pane state (persisted)
# --------------------------------------------------------------------------- #
def pane_path() -> Path:
    """Kept for callers/tests; layout state lives in :mod:`heusc.panes`."""
    from . import panes

    return panes.path()


def current_pane() -> Optional[Dict[str, Any]]:
    """The focused pane, if any."""
    from . import panes

    return panes.focused()


def pane_list() -> List[Dict[str, Any]]:
    from . import panes

    return panes.all_panes()


def focus_pane(index: int) -> Dict[str, Any]:
    """Focus pane ``index`` (1-based) and make it the active context."""
    from . import panes

    pane = panes.focus(index)
    if not pane:
        return {"ok": False, "error": f"only {panes.count()} pane(s) open"}
    _remember(pane)
    return {"ok": True, "pane": pane}


def close_pane(index: Optional[int] = None) -> None:
    """Close one pane (1-based) or the focused one."""
    from . import panes

    remaining = panes.close(index)
    try:
        from . import context

        if remaining:
            context.set_active(remaining)
        else:
            context.clear_active()
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not update context: %s", e)


def _build_pane(
    app: str,
    title: str,
    source: str,
    text: str,
    meta: str = "",
) -> Dict[str, Any]:
    return {
        "app": app,
        "title": title or source or app,
        "source": source,
        "text": (text or "")[:MAX_PANE_CHARS],
        "meta": meta,
        "truncated": len(text or "") > MAX_PANE_CHARS,
    }


def _set_pane(
    app: str,
    title: str,
    source: str,
    text: str,
    meta: str = "",
    beside: bool = False,
) -> Dict[str, Any]:
    pane = _build_pane(app, title, source, text, meta)
    from . import panes

    panes.open_pane(pane, beside=beside)
    _remember(pane)
    return pane


def _remember(pane: Dict[str, Any]) -> None:
    """Record the pane as the working context (and on the MRU stack)."""
    try:
        from . import context

        context.set_active(pane)
    except Exception as e:  # noqa: BLE001 - context must never break a pane
        logger.warning("Could not update context: %s", e)


# --------------------------------------------------------------------------- #
# Target detection
# --------------------------------------------------------------------------- #
def is_url(target: str) -> bool:
    return bool(re.match(r"^https?://", (target or "").strip(), re.IGNORECASE))


def looks_like_target(target: str) -> bool:
    """Cheap test so "open the door" is not mistaken for "open a file"."""
    t = (target or "").strip().strip('"').strip("'")
    if not t:
        return False
    if is_url(t):
        return True
    if t.startswith(("~", ".", "/", "\\")) or "\\" in t:
        return True
    # A bare filename needs a plausible extension, and existing is best.
    if Path(t).expanduser().exists():
        return True
    return bool(re.search(r"\.[A-Za-z0-9]{1,8}$", t))


# --------------------------------------------------------------------------- #
# HTML -> text
# --------------------------------------------------------------------------- #
class _TextExtractor(HTMLParser):
    _SKIP = {"script", "style", "noscript", "template", "svg"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._title = ""
        self._in_title = False
        self.parts: List[str] = []

    def handle_starttag(self, tag, attrs):  # noqa: ANN001 - stdlib signature
        if tag in self._SKIP:
            self._skip_depth += 1
        elif tag == "title":
            self._in_title = True
        elif tag in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "section", "article"):
            self.parts.append("\n")

    def handle_endtag(self, tag):  # noqa: ANN001
        if tag in self._SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in ("p", "div", "li", "tr", "h1", "h2", "h3", "h4", "section", "article"):
            self.parts.append("\n")

    def handle_data(self, data):  # noqa: ANN001
        if self._skip_depth:
            return
        if self._in_title:
            self._title += data
            return
        if data.strip():
            self.parts.append(data)

    @property
    def title(self) -> str:
        return " ".join(self._title.split())

    def text(self) -> str:
        raw = "".join(self.parts)
        lines = [" ".join(line.split()) for line in raw.splitlines()]
        out: List[str] = []
        for line in lines:
            if line:
                out.append(line)
            elif out and out[-1]:
                out.append("")
        return "\n".join(out).strip()


def html_to_text(html: str) -> tuple[str, str]:
    parser = _TextExtractor()
    try:
        parser.feed(html)
    except Exception:  # noqa: BLE001 - malformed pages still yield partial text
        pass
    return parser.title, parser.text()


# --------------------------------------------------------------------------- #
# Capabilities
# --------------------------------------------------------------------------- #
def _audit(action: str, detail: str, result: str, ok: bool) -> None:
    try:
        from . import safety

        safety.audit(f"apps:{action}", detail[:200], result[:200], ok=ok)
    except Exception:  # noqa: BLE001
        pass


def _denied(action: str, target: str, reason: str) -> Dict[str, Any]:
    return {"ok": False, "error": f"blocked: {reason}", "action": action, "target": target}


def open_file(path: str, beside: bool = False) -> Dict[str, Any]:
    from . import safety

    p = Path(path.strip().strip('"').strip("'")).expanduser()
    allowed, reason = safety.gate("apps:open_file", str(p))
    if not allowed:
        return _denied("open_file", str(p), reason)

    try:
        p = p.resolve()
    except OSError:
        pass
    if not p.exists():
        return {"ok": False, "error": f"no such file: {p}", "action": "open_file", "target": str(p)}
    if p.is_dir():
        try:
            entries = sorted(p.iterdir(), key=lambda x: (x.is_file(), x.name.lower()))
        except OSError as e:
            return {"ok": False, "error": str(e)}
        listing = "\n".join(
            f"{'dir ' if entry.is_dir() else 'file'}  {entry.name}" for entry in entries[:400]
        )
        meta = f"{sum(1 for e in entries if e.is_dir())} folders, {sum(1 for e in entries if e.is_file())} files"
        pane = _set_pane("files", p.name or str(p), str(p), listing, meta=meta, beside=beside)
        _audit("open_file", str(p), f"listed {len(entries)} entries", True)
        return {"ok": True, "pane": pane}

    suffix = p.suffix.lower()
    if suffix == ".pdf":
        text, meta = _read_pdf(p)
    elif suffix in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
        try:
            raw = p.read_bytes()
        except OSError as e:
            return {"ok": False, "error": str(e)}
        if len(raw) > MAX_SCREENSHOT_BYTES:
            return {"ok": False, "error": f"image is too large to show ({len(raw) // 1024} KB)"}
        mime = {"jpg": "jpeg", ".jpeg": "jpeg"}.get(suffix.lstrip("."), suffix.lstrip("."))
        uri = f"data:image/{mime};base64,{base64.b64encode(raw).decode('ascii')}"
        pane = _build_pane("files", p.name, str(p), "", meta=f"image · {len(raw) // 1024} KB")
        pane["image"] = uri
        pane["kind"] = "image"
        _write_pane(pane, beside=beside)
        _audit("open_file", str(p), "image", True)
        return {"ok": True, "pane": pane}
    else:
        try:
            with p.open("r", encoding="utf-8", errors="replace") as fh:
                text = fh.read(MAX_READ_CHARS)
        except OSError as e:
            return {"ok": False, "error": str(e)}
        try:
            size = p.stat().st_size
        except OSError:
            size = len(text)
        meta = f"{len(text.splitlines())} lines · {size} bytes"
        if size > len(text):
            meta += " · truncated"

    pane = _set_pane("files", p.name, str(p), text, meta=meta, beside=beside)
    _audit("open_file", str(p), f"opened ({len(text)} chars)", True)
    return {"ok": True, "pane": pane}


def _write_pane(pane: Dict[str, Any], beside: bool = False) -> Dict[str, Any]:
    from . import panes

    panes.open_pane(pane, beside=beside)
    _remember(pane)
    return pane


def _read_pdf(path: Path) -> tuple[str, str]:
    if not module_available("pypdf"):
        return (
            f"[PDF] {path.name}\n\nInstall pypdf to read PDFs:\n    pip install pypdf",
            "pdf · pypdf not installed",
        )
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        pages = []
        for i, page in enumerate(reader.pages[:60], start=1):
            try:
                pages.append(f"--- page {i} ---\n{page.extract_text() or ''}")
            except Exception:  # noqa: BLE001
                pages.append(f"--- page {i} ---\n(unreadable page)")
        text = "\n\n".join(pages).strip()
        return text or "[PDF] no extractable text", f"pdf · {len(reader.pages)} pages"
    except Exception as e:  # noqa: BLE001
        return f"[PDF] could not read {path.name}: {e}", "pdf · error"


def open_url(url: str, beside: bool = False) -> Dict[str, Any]:
    from . import safety

    url = url.strip().strip('"').strip("'")
    if not is_url(url):
        return {"ok": False, "error": "only http(s) URLs are supported", "action": "open_url"}
    allowed, reason = safety.gate("apps:open_url", url)
    if not allowed:
        return _denied("open_url", url, reason)

    title, text, meta = "", "", ""
    try:
        if module_available("playwright"):
            try:
                from playwright.sync_api import sync_playwright

                with sync_playwright() as p:
                    browser = p.chromium.launch()
                    page = browser.new_page(viewport={"width": 1200, "height": 900})
                    page.goto(url, wait_until="domcontentloaded", timeout=20_000)
                    title = page.title()
                    text = page.inner_text("body")
                    browser.close()
                meta = "rendered · playwright"
            except Exception as e:  # noqa: BLE001 - fall back to plain HTTP
                logger.info("Playwright failed (%s); using requests", e)

        if not text:
            import requests

            response = requests.get(
                url,
                timeout=15,
                headers={"User-Agent": "HEUSC/0.2 (+local agent)"},
            )
            response.raise_for_status()
            title, text = html_to_text(response.text)
            meta = f"http {response.status_code} · {len(response.text)} bytes"

    except Exception as e:  # noqa: BLE001
        _audit("open_url", url, f"failed: {e}", False)
        return {"ok": False, "error": f"could not fetch: {e}", "action": "open_url", "target": url}

    if not text.strip():
        text = "(the page produced no readable text)"
    parsed = urlparse(url)
    pane = _set_pane("browser", title or parsed.netloc or url, url, text, meta=meta, beside=beside)
    _audit("open_url", url, f"opened {len(text)} chars", True)
    return {"ok": True, "pane": pane}


def open_target(target: str, beside: bool = False) -> Dict[str, Any]:
    target = (target or "").strip()
    if not target:
        return {"ok": False, "error": "nothing to open"}

    # "open it" / "open that document": use the active target.
    if _is_reference(target):
        resolved = _resolve(target)
        if not resolved:
            return {
                "ok": False,
                "error": "nothing is open yet - open a file or a page first",
            }
        target = resolved

    if is_url(target):
        return open_url(target, beside=beside)
    return open_file(target, beside=beside)


def run_terminal(command: str) -> Dict[str, Any]:
    """Terminal app: one allowlisted command, output shown in the pane."""
    command = (command or "").strip()
    if not command:
        return {"ok": False, "error": "no command"}

    from .perception import take_action

    output = str(take_action(f"shell {command}", {}))
    lowered = output.lower()
    ok = "returncode: 0" in lowered and not any(
        marker in lowered for marker in ("denied", "blocked", "timed out")
    )
    pane = _set_pane("terminal", command, "terminal", output, meta="allowlisted shell")
    _audit("terminal", command, output[:120], ok)
    return {"ok": ok, "pane": pane, "output": output}


# --------------------------------------------------------------------------- #
# Summarize (extractive offline, model when available)
# --------------------------------------------------------------------------- #
_HEADING_RE = re.compile(
    r"^\s*(?:section|chapter|part|article|page)\s+[A-Za-z0-9]+\b", re.IGNORECASE
)


def _extractive(text: str, focus: str = "", max_lines: int = 10) -> str:
    """Offline summary: the focused section, or the opening lines."""
    lines = [line.rstrip() for line in (text or "").splitlines()]
    if focus:
        needle = focus.lower().strip()
        hit = -1
        for i, line in enumerate(lines):
            if needle and needle in line.lower():
                hit = i
                break
        if hit < 0 and needle.startswith(("section ", "chapter ", "part ", "page ")):
            keyword, _, number = needle.partition(" ")
            pattern = re.compile(rf"^\s*{keyword}\s+{re.escape(number)}\b", re.IGNORECASE)
            for i, line in enumerate(lines):
                if pattern.match(line):
                    hit = i
                    break
        if hit >= 0:
            picked: List[str] = []
            for line in lines[hit:]:
                stripped = line.strip()
                if not stripped:
                    if picked and picked[-1] != "":
                        picked.append("")
                    continue
                if picked and _HEADING_RE.match(stripped) and sum(1 for p in picked if p) > 1:
                    break
                picked.append(stripped)
                if sum(1 for p in picked if p) >= max_lines:
                    break
            while picked and not picked[-1]:
                picked.pop()
            if picked:
                return "\n".join(picked)

    picked = [line.strip() for line in lines if line.strip()][:max_lines]
    return "\n".join(picked) + ("\n…" if len(picked) >= max_lines else "")


def summarize(target: str, focus: str = "", beside: bool = False) -> Dict[str, Any]:
    """Open a target and summarize it. Returns ``{ok, pane, summary, backend}``."""
    opened = open_target(target, beside=beside)
    if not opened.get("ok"):
        return opened

    pane = opened["pane"]
    text = pane.get("text", "")[:MAX_SUMMARY_INPUT]

    from . import brain

    prompt = "Summarize the following document"
    if focus:
        prompt += f", focusing on: {focus}"
    prompt += " in at most 8 bullet points.\n\n" + text

    backend = brain.choose_backend(prompt)
    if backend is None:
        summary = _extractive(text, focus)
        used = "extractive (no model)"
    else:
        result = brain.chat(prompt, force=backend)
        summary = str(result.get("reply", "")).strip() or _extractive(text, focus)
        used = result.get("backend", backend)

    return {
        "ok": bool(summary),
        "pane": pane,
        "summary": summary,
        "backend": used,
        "focus": focus,
    }


# --------------------------------------------------------------------------- #
# Ask about what is open (follow-up questions)
# --------------------------------------------------------------------------- #
_ASK_STOP = {
    "the", "and", "for", "does", "did", "say", "says", "said", "about", "what",
    "which", "who", "where", "when", "why", "how", "this", "that", "these",
    "those", "there", "here", "from", "with", "have", "has", "had", "you",
    "your", "can", "could", "would", "should", "document", "file", "page",
    "tell", "give", "please", "any", "anything", "something", "mention",
    "mentions", "mentioning", "regarding", "into", "under", "over",
}


def _terms(question: str) -> List[str]:
    words = re.findall(r"[a-z0-9']+", (question or "").lower())
    return [w for w in words if len(w) > 2 and w not in _ASK_STOP]


def _search(text: str, question: str, max_lines: int = 8) -> str:
    """Offline keyword search over the open document."""
    terms = _terms(question)
    if not terms:
        return ""
    scored: List[tuple[int, str]] = []
    for line in (text or "").splitlines():
        low = line.lower()
        score = sum(1 for t in terms if t in low)
        if score:
            scored.append((score, line.strip()))
    if not scored:
        return ""
    scored.sort(key=lambda pair: -pair[0])
    picked: List[str] = []
    seen = set()
    for _score, line in scored:
        if not line or line in seen:
            continue
        seen.add(line)
        picked.append(line)
        if len(picked) >= max_lines:
            break
    return "\n".join(picked)


def ask_pane(question: str) -> Dict[str, Any]:
    """Answer a question about the active pane, without naming it again."""
    pane = current_pane()
    if pane is None:
        # The pane was closed; the context stack still knows the last target.
        from . import context

        entry = context.current()
        if entry and entry.get("source"):
            opened = open_target(entry["source"])
            if opened.get("ok"):
                pane = opened["pane"]
    if not pane:
        return {"ok": False, "error": "nothing is open yet - open a file or a page first"}
    text = (pane.get("text") or "").strip()
    if not text:
        return {"ok": False, "error": f"{pane.get('title', 'the pane')} has no readable text"}

    from . import brain

    excerpt = text[: MAX_SUMMARY_INPUT * 2]
    prompt = (
        "Answer the question using only this document. Quote the relevant lines. "
        "If the document does not answer it, say so plainly.\n\n"
        f"Document: {pane.get('title', '')}\n{excerpt}\n\nQuestion: {question}"
    )
    backend = brain.choose_backend(prompt)
    if backend is None:
        answer = _search(text, question)
        if not answer:
            answer = (
                f"I could not find that in {pane.get('title', 'the document')}.\n\n"
                + _extractive(text, "", max_lines=6)
            )
        return {"ok": True, "pane": pane, "answer": answer, "backend": "extractive (no model)"}

    result = brain.chat(prompt, force=backend)
    answer = str(result.get("reply", "")).strip()
    if not answer:
        answer = _search(text, question)
    return {
        "ok": bool(answer),
        "pane": pane,
        "answer": answer,
        "backend": result.get("backend", backend),
    }


def reopen(index: int = 1) -> Dict[str, Any]:
    """Reopen the ``index``-th most recent target (1 = current)."""
    from . import context

    stack = context.recent()
    if not stack:
        return {"ok": False, "error": "no recent targets"}
    if index < 1 or index > len(stack):
        return {"ok": False, "error": f"only {len(stack)} recent target(s); /context lists them"}
    return open_target(stack[index - 1]["source"])


# --------------------------------------------------------------------------- #
# Goal parsing (used by the shell)
# --------------------------------------------------------------------------- #
_OPEN_RE = re.compile(r"^(?:open|show|view|read|display|reopen)\s+(.+)$", re.IGNORECASE)
_SUM_RE = re.compile(
    r"^(?:summari[sz]e|sum\s*up|tldr|tl;dr)\s+(.+)$", re.IGNORECASE
)
_FOCUS_RE = re.compile(
    r"^(.*?)\s+(focusing\s+on|focus\s+on|about|section|chapter|page)\s+(.+)$",
    re.IGNORECASE,
)
_FOCUS_ONLY_RE = re.compile(
    r"^(?:section|chapter|part|page)\s+([A-Za-z0-9.\-]+)$", re.IGNORECASE
)


def _normalize_focus(connector: str, rest: str) -> str:
    connector = connector.lower()
    rest = rest.strip()
    if connector in ("section", "chapter", "page"):
        return f"{connector} {rest}"
    return rest


def _resolve(target: str) -> Optional[str]:
    """Resolve "it" / "that document" to the active source, else ``None``."""
    try:
        from . import context
    except Exception:  # noqa: BLE001
        return None
    return context.resolve_target(target)


def parse_goal(text: str) -> Optional[Dict[str, Any]]:
    """Map "open X" / "summarize X [focus Y]" onto app capabilities.

    ``X`` may be a reference ("it", "that document", "the page"), in which case
    it resolves to whatever is currently open. A bare "section 4" also means
    "section 4 of the active document".
    """
    raw = (text or "").strip()

    match = _SUM_RE.match(raw)
    if match:
        rest = match.group(1).strip()
        focus = ""
        target = rest
        focus_match = _FOCUS_RE.match(rest)
        if focus_match:
            target = focus_match.group(1).strip()
            focus = _normalize_focus(focus_match.group(2), focus_match.group(3))

        resolved = _resolve(target)
        if resolved:
            return {"capability": "summarize", "target": resolved, "focus": focus}
        if looks_like_target(target):
            return {"capability": "summarize", "target": target, "focus": focus}
        if _FOCUS_ONLY_RE.match(rest):
            try:
                from . import context

                current = context.active()
            except Exception:  # noqa: BLE001
                current = None
            if current:
                return {
                    "capability": "summarize",
                    "target": current["source"],
                    "focus": rest,
                }
        return None

    match = _OPEN_RE.match(raw)
    if match:
        target = match.group(1).strip()
        resolved = _resolve(target)
        if resolved:
            return {"capability": "open", "target": resolved}
        if looks_like_target(target):
            return {"capability": "open", "target": target}
        if _resolve(target) is None and _is_reference(target):
            # "open it" with nothing open: let the caller explain that.
            return {"capability": "open", "target": target}
    return None


def _is_reference(target: str) -> bool:
    try:
        from . import context

        return context.is_reference(target)
    except Exception:  # noqa: BLE001
        return False

from __future__ import annotations

import io
import os
import re
import threading
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable

import pdfplumber
from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from answers import after_same, number, plain, says
from cytonn_weekly.fixed_income import mmf_daily
from cytonn_weekly.weekly import fund_snip
from cytonn_weekly.weekly.fund_snip import match_key
from cytonn_weekly.weekly.inputs import InputError

# The ranking is the main tool's own data (the fund list, every earlier day and its PDF), so this page replaces its page without losing any of it.
MAIN_DATA = Path(os.environ.get("CYTONN_MAIN_DATA") or Path(__file__).resolve().parent.parent / "backend" / "data")
ROOT = MAIN_DATA / "inputs" / "weekly"

READS: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()


def _currency(text: str) -> str | None:
    t = text.strip().lower()
    if t in ("usd", "us", "dollar", "dollars", "$"):
        return "USD"
    return "KES" if t in ("kes", "ksh", "kshs", "shilling", "shillings") else None


def likely_match(name: str, listed: list[str]) -> str | None:
    """The listed fund this name probably is under another spelling: it starts the same way, or the list holds the initials ("AA Kenya Shillings Fund" for "African Alliance Kenya ...")."""
    key, words = match_key(name)[:4], re.findall(r"[A-Za-z]+", name)
    return next((n for n in listed if match_key(n)[:4] == key
                 or (re.match(r"[A-Z]{2,3}\b", n) and "".join(w[0] for w in words[:len(n.split()[0])]).upper() == n.split()[0])), None)


def items(s: dict[str, Any]) -> list[dict[str, Any]]:
    """Everything still open once the page is read, in the order I ask it, each with an id the board can send back."""
    out: list[dict[str, Any]] = []
    for r in s["rows"]:
        if r["unresolved"]:
            out.append({"kind": "cell", "id": f"cell:{r['id']}", "row": r["id"], "missing": r["unresolved"][0], "name": r["name"], "currency": r["currency"], "rate": r["rate"]})
    for fund in s["duplicates"]:
        out.append({"kind": "duplicate", "id": f"dup:{fund}", "fund": fund,
                    "rows": [{"id": r["id"], "rate": r["rate"]} for r in s["rows"] if r["duplicate"] and (r["list_name"] or r["name"]) == fund]})
    seen = set()
    for r in s["rows"]:
        if r["group"] in ("new", "new_usd") and (r["name"], r["currency"]) not in seen:
            seen.add((r["name"], r["currency"]))
            listed = s["settings"]["include_usd" if r["currency"] == "USD" else "include"]
            out.append({"kind": "new_fund", "id": f"new:{r['name']}|{r['currency']}", "name": r["name"], "currency": r["currency"], "rate": r["rate"],
                        "listed": listed, "maybe": likely_match(r["name"], listed)})
    for f in s["not_on_page"]:
        out.append({"kind": "missing_rate", "id": f"miss:{f['fund']}|{f['currency']}", **f, "left": len(s["not_on_page"]),
                    "funds": [f"{g['fund']} ({g['currency']})" for g in s["not_on_page"]]})
    return out


def next_ask(s: dict[str, Any]) -> dict[str, Any]:
    """The one thing still open: the snip, the reading, then the first of the open items."""
    if not s["image"]:
        return {"kind": "snip"}
    if not s["read"]:
        return {"kind": "read"}
    return (items(s) or [{"kind": "done" if s["ranking"] else "ready"}])[0]


def find_funds(day: date, query: str) -> list[dict[str, Any]]:
    """The funds on this day that the analyst's words name ("absa", "absa usd"): read off the paper, typed, or marked as not in it."""
    words = query.lower().split()
    want = next((c for w in words if (c := _currency(w))), None)
    words = [w for w in words if not _currency(w)]
    s = mmf_daily.state(day, ROOT)
    every = ([{"fund": r["list_name"] or r["name"], "currency": r["currency"], "rate": r["rate"], "row": r["id"]} for r in s["rows"] if r["name"] and r["currency"]]
             + [{**t, "row": None} for t in s["typed"]] + [{**a, "rate": None, "row": None} for a in s["absent"]])
    return [f for f in every if words and (not want or f["currency"] == want) and all(w in f["fund"].lower() for w in words)]


def label(day: date) -> str:
    return f"{day.strftime('%A')} {day.day} {day.strftime('%B %Y')}"


def view(day: date) -> dict[str, Any]:
    s = mmf_daily.state(day, ROOT)
    reading = READS.get(day.isoformat())
    return {"day": day.isoformat(), "day_label": label(day),
            "source": (s["image"] or {}).get("source", ""), "read": s["read"], "kes": s["kes"], "usd": s["usd"], "ranking": s["ranking"],
            "next": next_ask(s), "todo": items(s) if s["read"] else [], "reading": reading and {"state": reading["state"], "seconds": int(time.time() - reading["t0"]), "error": reading.get("error")}}


def register(app: Any, card: Callable[..., dict], refuse: Callable[..., Exception], failure: Callable[[Exception], dict]) -> None:
    def day_of(text: str) -> date:
        try:
            return mmf_daily.parse_day(text)
        except InputError as exc:
            raise refuse(422, card("That isn't a day I can use", str(exc), ["Write it like 2026-12-16."], tone="warn"))

    HINT = {"cell": "Type it again, or say “ignore” to leave that row out.", "duplicate": "Type the number of the row to ignore.",
            "new_fund": "Say “add”, “leave out”, or “same as” and a listed fund.",
            "missing_rate": "Type the percentage, or say “remove” to rank without it.", "add": "Check the name, the currency and the rate, then add it again."}

    def refused(exc: InputError, kind: str) -> Exception:
        return refuse(422, card("That didn't pass my checks", str(exc), [HINT.get(kind, "Try again.")], tone="warn"))

    def keep(day: date, fixes: dict | None = None, typed: list | None = None, absent: list | None = None) -> None:
        entry = mmf_daily._entry(day, ROOT)
        have = mmf_daily._edits(day, entry, ROOT)
        merged = {**have["fixes"]}
        for rid, fix in (fixes or {}).items():
            merged[rid] = {**merged.get(rid, {}), **fix}
        mmf_daily.set_edits(day, merged, have["typed"] + (typed or []), ROOT, have["absent"] + (absent or []))

    @app.get("/api/mmf-days")
    def days() -> dict[str, Any]:
        return {"days": mmf_daily.history(ROOT)}

    @app.get("/api/mmf/{day}")
    def get_day(day: str) -> dict[str, Any]:
        return view(day_of(day))

    async def snip_of(request: Request) -> bytes:
        data = await request.body()
        if len(data) > mmf_daily.MAX_BYTES:
            raise refuse(413, card("That image is too big", f"The limit is {mmf_daily.MAX_BYTES // 1_048_576} MB.",
                                   ["Save a smaller copy of the snip and send that."], tone="warn"))
        return data

    @app.post("/api/mmf-date")
    async def printed_date(request: Request) -> dict[str, Any]:
        """The date printed on a snip, before it is filed.  Null when it shows none, so the page asks instead of using today."""
        data = await snip_of(request)
        try:
            day = await run_in_threadpool(mmf_daily.printed_day, data)
        except Exception as exc:  # noqa: BLE001 - not finding a date must never stop the upload: the analyst is asked for it
            print(f"mmf: could not look for the snip's date: {exc}", flush=True)
            day = None
        return {"day": day and day.isoformat(), "label": day and label(day)}

    @app.put("/api/mmf/{day}/snip")
    async def put_snip(day: str, request: Request, source: str = "") -> dict[str, Any]:
        when = day_of(day)
        data = await snip_of(request)
        try:
            await run_in_threadpool(mmf_daily.store, when, data, source, ROOT)
        except InputError as exc:
            raise refuse(422, card("I can't use that file", str(exc), ["Send the snip as a PNG or JPEG."], tone="warn"))
        READS.pop(when.isoformat(), None)
        return view(when)

    @app.post("/api/mmf/{day}/read")
    def start_read(day: str) -> dict[str, Any]:
        when = day_of(day)
        key = when.isoformat()

        def work() -> None:
            try:
                mmf_daily.read(when, ROOT)
                outcome = {"state": "done"}
            except InputError as exc:
                outcome = {"state": "failed", "error": card("I can't read that yet", str(exc), ["Send the snip again."])}
            except Exception as exc:  # noqa: BLE001 - shown to the analyst as a card
                outcome = {"state": "failed", "error": failure(exc)}
            with _LOCK:
                READS[key].update(outcome)

        with _LOCK:
            if READS.get(key, {}).get("state") != "reading":
                READS[key] = {"state": "reading", "t0": time.time()}
                threading.Thread(target=work, daemon=True).start()
        return view(when)

    def apply(when: date, ask: dict[str, Any], value: str) -> None:
        kind, low = ask["kind"], value.lower()
        if kind == "cell":
            rid = str(ask["row"])
            if says(value, "skip"):
                keep(when, {rid: {"ignore": True}})
            elif ask["missing"] == "currency":
                cur = _currency(value) or next((c for w, c in (("usd", "USD"), ("dollar", "USD"), ("$", "USD"), ("kes", "KES"), ("ksh", "KES"), ("shilling", "KES")) if w in low), None)
                if not cur:
                    raise InputError("Say USD or KES.")
                keep(when, {rid: {"currency": cur}})
            elif ask["missing"] == "rate":
                keep(when, {rid: {"rate": number(value) or value.rstrip("% ")}})
            else:
                keep(when, {rid: {ask["missing"]: value.rstrip("% ")}})
        elif kind == "duplicate":
            ids = [str(r["id"]) for r in ask["rows"]]
            pick = number(value)
            if pick not in ids:
                raise InputError(f"Say which row to ignore: {' or '.join(ids)}.")
            keep(when, {pick: {"ignore": True}})
        elif kind == "new_fund":
            cur = ask["currency"] or "KES"
            named = after_same(value) or (plain(value) if any(match_key(n) == match_key(value) for n in ask["listed"]) else None)
            if named is not None:
                target = next((n for n in ask["listed"] if match_key(n) == match_key(named)), None)
                if not target:
                    raise InputError(f"{named!r} is not on the list of funds.")
                fund_snip.decide(ask["name"], "alias", to=target, root=ROOT, currency=cur)
            elif says(value, "skip"):
                fund_snip.decide(ask["name"], "exclude", root=ROOT, currency=cur)
            elif says(value, "add"):
                if ask.get("maybe") and plain(value) in ("yes", "yeah", "ok", "okay", "sure"):   # a plain yes to my suggestion
                    fund_snip.decide(ask["name"], "alias", to=ask["maybe"], root=ROOT, currency=cur)
                else:
                    fund_snip.decide(ask["name"], "include", root=ROOT, currency=cur)
            else:
                raise InputError("Say “add”, “leave out”, or “same as” and the fund's name on the list.")
        elif kind == "missing_rate":
            missing = mmf_daily.state(when, ROOT)["not_on_page"]
            # a fund named in the sentence ("Ndovu 10.47", "ndovu's rate is 10.47"); with no name it is the one asked about
            named = [f for f in missing if f["fund"].split()[0].lower() in plain(value)]
            if len(named) > 1 and "usd" in low:
                named = [f for f in named if f["currency"] == "USD"]
            if says(value, "all") and not named:
                keep(when, absent=[{"fund": f["fund"], "currency": f["currency"]} for f in missing])
            else:
                if not named and re.search(r"[a-z]{3,}", re.sub(r"not in today.?s paper|absent|not there|skip|rate|is|%", "", low)) and not says(value, "absent"):
                    raise InputError(f"I couldn't tell which fund that is. The ones waiting: {', '.join(f['fund'] for f in missing)}.")
                fund = (named or [{"fund": ask["fund"], "currency": ask["currency"]}])[0]
                if says(value, "absent"):
                    keep(when, absent=[{"fund": fund["fund"], "currency": fund["currency"]}])
                elif number(value):
                    keep(when, typed=[{"fund": fund["fund"], "rate": number(value), "currency": fund["currency"]}])
                else:
                    raise InputError("Type the percentage, like “Ndovu 10.47”, or say “remove” to rank without it.")
        else:
            raise InputError("There is nothing waiting for an answer.")

    @app.post("/api/mmf/{day}/answer")
    async def answer(day: str, request: Request) -> dict[str, Any]:
        when, body = day_of(day), await request.json()
        ask, value = next_ask(mmf_daily.state(when, ROOT)), str(body.get("value", "")).strip()
        if body.get("kind") != ask["kind"]:
            raise refuse(409, card("That question has already been answered", "The page was showing an older question.",
                                   ["I'll ask the current one."], tone="info"))
        try:
            apply(when, ask, value)
        except InputError as exc:
            raise refused(exc, ask["kind"])
        return view(when)

    @app.post("/api/mmf/{day}/fix")
    async def fix(day: str, request: Request) -> dict[str, Any]:
        """Several answers at once, from the board: each names an open item by its id; one that fails is reported and the rest still count."""
        when, body = day_of(day), await request.json()
        errors: dict[str, str] = {}
        for given in body.get("items", []):
            ask = next((i for i in items(mmf_daily.state(when, ROOT)) if i["id"] == given.get("id")), None)
            if ask is None:
                continue
            try:
                apply(when, ask, str(given.get("value", "")).strip())
            except InputError as exc:
                errors[ask["id"]] = str(exc)
        return {"view": view(when), "errors": errors}
    @app.post("/api/mmf/{day}/edit")
    async def change(day: str, request: Request) -> dict[str, Any]:
        """Change a rate already given: with no value, or when the words name more than one fund, only say which funds they are."""
        when, body = day_of(day), await request.json()
        found, value = find_funds(when, str(body.get("query", ""))), str(body.get("value", "")).strip().rstrip("% ")
        if not value or len(found) != 1:
            return {"funds": found, "view": None}
        fund = found[0]
        try:
            if fund["row"] is not None:
                keep(when, {str(fund["row"]): {"rate": value}})
            else:
                have = mmf_daily._edits(when, mmf_daily._entry(when, ROOT), ROOT)
                key = (match_key(fund["fund"]), fund["currency"])
                other = lambda x: (match_key(x["fund"]), x["currency"]) != key  # noqa: E731
                mmf_daily.set_edits(when, have["fixes"], [t for t in have["typed"] if other(t)] + [{"fund": fund["fund"], "rate": value, "currency": fund["currency"]}],
                                    ROOT, [a for a in have["absent"] if other(a)])
        except InputError as exc:
            raise refused(exc, "cell")
        return {"funds": [{**fund, "rate": value}], "view": view(when)}

    @app.post("/api/mmf/{day}/add")
    async def add(day: str, request: Request) -> dict[str, Any]:
        """A fund typed in by hand for this day alone: the paper does not carry it and the fund list is left as it is."""
        when, body = day_of(day), await request.json()
        try:
            keep(when, typed=[{"fund": str(body.get("fund", "")), "rate": str(body.get("rate", "")).rstrip("% "), "currency": body.get("currency")}])
        except InputError as exc:
            raise refused(exc, "add")
        return view(when)

    @app.post("/api/mmf/{day}/generate")
    def make(day: str) -> dict[str, Any]:
        when = day_of(day)
        try:
            mmf_daily.generate(when, ROOT)
        except InputError as exc:
            raise refuse(422, card("I can't make the ranking yet", str(exc), ["Answer what is still open, then ask again."], tone="warn"))
        return view(when)

    @app.get("/api/mmf/{day}/pdf")
    def pdf(day: str) -> Response:
        when = day_of(day)
        data = mmf_daily.pdf(when, ROOT)
        if data is None:
            raise refuse(404, card("There's no ranking for that day yet", "I haven't made one.", ["Send the day's snip and I'll make it."], tone="info"))
        name = f"MMF Ranking {when.strftime('%d %B %Y').lstrip('0')}.pdf"
        return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    # A picture, not the PDF: a browser or download manager that sees a PDF saves it the moment the page shows it.
    @app.get("/api/mmf/{day}/preview.png")
    def preview(day: str) -> Response:
        data = mmf_daily.pdf(day_of(day), ROOT)
        if data is None:
            raise refuse(404, card("There's no ranking for that day yet", "I haven't made one.", ["Send the day's snip and I'll make it."], tone="info"))
        out = io.BytesIO()
        with pdfplumber.open(io.BytesIO(data)) as doc:
            doc.pages[0].to_image(resolution=110).save(out, format="PNG")
        return Response(out.getvalue(), media_type="image/png", headers={"Cache-Control": "no-store"})

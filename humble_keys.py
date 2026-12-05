#!/usr/bin/env python3
"""Export Humble Bundle game keys to keys.csv, and optionally reveal unrevealed ones.

Usage:
  python3 humble_keys.py               # fetch from Humble, save raw/, write keys.csv
  python3 humble_keys.py --offline     # re-parse raw/library.json without contacting Humble
  python3 humble_keys.py --reveal --dry-run   # show which keys WOULD be revealed
  python3 humble_keys.py --reveal      # reveal them (asks for confirmation first)
  python3 humble_keys.py --help        # all options (--only, --limit, --platforms, --prefer, --yes)

Auth: put the full Cookie request header from your logged-in browser in .env:
  HUMBLE_COOKIE=<value>

How it works (Humble's late-2026 site): the /home/library page calls a Next.js
server action named "filterUserLibrary" (a paginated search). We find that
action's current ID in the page's JS, then call it page by page.

SAFETY: without --reveal, the only action called is filterUserLibrary (a
read-only search). With --reveal, "redeemEntitlementAction" is called for each
planned key -- this is PERMANENT (a revealed key can no longer be sent as a gift)
and is only done after an explicit confirmation. Keyless/account-link platforms
(Epic keyless, Battle.net keyless, ...) are never touched.
"""
import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote

import requests

HERE = Path(__file__).resolve().parent
RAW = HERE / "raw"
OUT = HERE / "keys.csv"
SITE = "https://www.humblebundle.com"
LIBRARY = f"{SITE}/home/library"
ACTION_NAME = "filterUserLibrary"
REVEAL_ACTION = "redeemEntitlementAction"
# Platforms whose reveal simply shows a key string (seen in real data). Anything
# else (e.g. *_keyless, epic, rockstar_social) needs an account sign-in flow.
DEFAULT_PLATFORMS = "steam,gog,origin,generic,external_key,blizzard,uplay"
DEFAULT_PREFER = "steam,gog,epic,origin,uplay"
PAGE_SIZE = 100
UA = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"


def load_cookie():
    val = os.environ.get("HUMBLE_COOKIE")
    env = HERE / ".env"
    if not val and env.exists():
        for line in env.read_text().splitlines():
            if line.strip().startswith("HUMBLE_COOKIE="):
                val = line.split("=", 1)[1].strip()
    if not val:
        sys.exit("No HUMBLE_COOKIE in .env (see handoff.md for how to copy it).")
    if len(val) > 1 and val[0] == val[-1] and val[0] in "'\"":
        val = val[1:-1]
    if val.lower().startswith("cookie:"):
        val = val.split(":", 1)[1].strip()
    return val


def session():
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Cookie": load_cookie()})
    r = s.get(f"{SITE}/api/auth/session-status", timeout=30)
    if r.status_code != 200 or r.json().get("status") != "authenticated":
        sys.exit("Not logged in: cookie expired? Re-copy the Cookie header into .env.")
    return s


def find_action_id(s, name=ACTION_NAME, page_url=LIBRARY):
    """Find a Next.js server-action ID by name in a page's JS chunks."""
    html = s.get(page_url, timeout=30).text
    rx = re.compile(r'createServerReference\)\("([0-9a-f]{40,})"[^)]*"' + name + '"')
    for src in sorted(set(re.findall(r'(/_next/static/[^"\'\s\\]+\.js)', html))):
        m = rx.search(s.get(SITE + src, timeout=30).text)
        if m:
            return m.group(1)
    sys.exit(f"Could not find the {name} action in Humble's page JS; the site changed again.")


def fetch_page(s, action_id, page):
    # Mirrors the browser's request: React encodes the FormData argument as
    # multipart fields prefixed "_1_", and field "0" holds [prevState, "$K1"].
    fields = {
        "requestId": str(page), "query": "", "sort": "mostRecent", "cursor": str(PAGE_SIZE * page),
        "page": str(page), "limit": str(PAGE_SIZE), "hideRevealed": "false",
        "hideExpired": "false", "dateExpires": "",
    }
    prev = {"results": [], "pagination": {"page": 1, "totalPages": 1, "totalDocs": 0}, "success": True}
    files = [(f"_1_{k}", (None, v)) for k, v in fields.items()]
    files.append(("0", (None, json.dumps([prev, "$K1"]))))
    url = f"{LIBRARY}?page={page}"
    r = s.post(url, files=files, timeout=60, headers={
        "Next-Action": action_id, "Accept": "text/x-component",
        "Origin": SITE, "Referer": url,
    })
    r.raise_for_status()
    r.encoding = "utf-8"  # text/x-component has no charset; requests would guess latin-1
    # RSC response: lines like '0:{...}' and '1:{...result...}'
    for line in r.text.splitlines():
        if line.startswith("1:"):
            data = json.loads(line[2:])
            if not data.get("success"):
                sys.exit(f"Humble returned an error on page {page}: {data.get('error')}")
            return data
    sys.exit(f"Unexpected response on page {page}: {r.text[:200]!r}")


def fetch_group_keys(s, group_id):
    """GET a library group page; return (key objects, redemptionGroups) embedded in it."""
    r = s.get(f"{LIBRARY}/group/{group_id}", timeout=30)
    r.raise_for_status()
    r.encoding = "utf-8"
    html = r.text
    chunks = re.findall(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', html, re.S)
    payload = "".join(json.loads('"' + c + '"') for c in chunks)
    dec = json.JSONDecoder()
    keys, seen = [], set()
    for m in re.finditer(r'"redemptionData":', payload):
        # Walk back to the start of the enclosing {"id":... object and decode it.
        start = payload.rfind('{"id":"', 0, m.start())
        while start != -1:
            try:
                obj, end = dec.raw_decode(payload, start)
                if end > m.start() and isinstance(obj, dict) and "redemptionData" in obj:
                    break
            except json.JSONDecodeError:
                pass
            start = payload.rfind('{"id":"', 0, start)
        if start != -1 and obj["id"] not in seen:
            seen.add(obj["id"])
            keys.append(obj)
    groups = []
    i = payload.find('"redemptionGroups":')
    if i != -1:
        try:
            groups = dec.raw_decode(payload, payload.index("[", i))[0]
        except (ValueError, json.JSONDecodeError):
            groups = []
    return keys, groups


def fetch():
    s = session()
    action_id = find_action_id(s)
    print(f"Logged in; using {ACTION_NAME} action {action_id[:10]}...")
    items, page, total_pages = [], 1, 1
    while page <= total_pages:
        data = fetch_page(s, action_id, page)
        pg = data["pagination"]
        total_pages = pg["totalPages"]
        items.extend(data["results"])
        print(f"  page {page}/{total_pages}  ({len(items)}/{pg['totalDocs']} items)")
        page += 1
        time.sleep(1)

    # Older Humble Choice months (2019-2022) are "entitlement-group" items whose
    # keys live only on their group page; pull them out of that page's RSC payload.
    groups = [i for i in items if i.get("itemType") == "entitlement-group"]
    for n, g in enumerate(groups, 1):
        keys, rgroups = fetch_group_keys(s, g["id"])
        g.setdefault("entitlements", {})["keys"] = keys
        g["redemptionGroups"] = rgroups
        print(f"  group {n}/{len(groups)}: {g.get('title')}  ({len(keys)} keys)")
        time.sleep(1)

    save_raw(items)
    return s, items


def save_raw(items):
    RAW.mkdir(exist_ok=True)
    os.chmod(RAW, 0o700)
    p = RAW / "library.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1))
    os.chmod(tmp, 0o600)
    tmp.replace(p)


def parse_dt(v):
    if not v or not isinstance(v, str) or v.startswith("$"):
        return None
    try:
        return dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None


def build_rows(items):
    now = dt.datetime.now(dt.timezone.utc)
    rows, seen = [], set()
    for it in items:
        for k in (it.get("entitlements") or {}).get("keys") or []:
            if k.get("id") in seen:
                continue
            seen.add(k.get("id"))
            key = ((k.get("redemptionData") or {}).get("keyFormatted")) or ""
            exp = parse_dt(k.get("redemptionExpiryDate")) or parse_dt(k.get("unavailableAfter"))
            redeemed = parse_dt(k.get("redeemedAt"))
            gift = k.get("giftStatus")
            # giftStatus: "unassigned" (normal), "gifted" (gift link made), "claimed" (gift accepted)
            if gift == "claimed":
                status = "gift claimed by someone"
            elif gift == "gifted":
                status = "gift link created"
            elif not key and (k.get("redemptionData") or {}).get("externalAccountName"):
                status = f"redeemed to account {k['redemptionData']['externalAccountName']}"
            elif not key and redeemed:
                status = "redeemed (no key shown)"
            elif key or redeemed:
                status = "revealed"
            else:
                status = "unrevealed"
            flags = [f for f, on in (("expired", k.get("expired")),
                                     ("out of stock", k.get("outOfStock")),
                                     ("pre-order", k.get("preOrdered"))) if on]
            rows.append({
                "Game": k.get("title") or it.get("title") or "?",
                "Platform": k.get("keyIntegrationId") or k.get("type") or "",
                "Bundle/Collection": k.get("subTitle") or it.get("subTitle") or "",
                "Expires": exp.date().isoformat() if exp else "",
                "Days left": (exp - now).days if exp else "",
                "Status": ", ".join([status] + flags),
                "Revealed on": redeemed.date().isoformat() if redeemed else "",
                "Key": key,
            })

    # Choice games offered on two stores (e.g. Steam + Epic) are one game: once one
    # copy is revealed, label the unrevealed alternate instead of counting it as unrevealed.
    by_game = {}
    for r in rows:
        by_game.setdefault((r["Game"], r["Bundle/Collection"]), []).append(r)
    for copies in by_game.values():
        done = [c["Platform"] for c in copies if not c["Status"].startswith("unrevealed")]
        if done and len(copies) > 1:
            for c in copies:
                if c["Status"].startswith("unrevealed"):
                    c["Status"] = c["Status"].replace("unrevealed", f"alternate store (claimed on {done[0]})", 1)

    def sort_key(r):
        d = r["Days left"]
        if d == "":
            return (2, 0, r["Game"].lower())
        return (0 if d >= 0 else 1, abs(d), r["Game"].lower())
    rows.sort(key=sort_key)
    return rows


def is_revealed(k):
    rd = k.get("redemptionData") or {}
    return bool(rd.get("keyFormatted") or k.get("redeemedAt") or rd.get("externalAccountName"))


def plan_reveals(items, platforms, prefer, only):
    """Decide which unrevealed keys are safe to reveal. Returns (plan, skipped)."""
    eligible = {}  # entitlementId -> eligible flag from old-Choice "pick N" groups
    for it in items:
        for g in it.get("redemptionGroups") or []:
            for o in g.get("options") or []:
                eligible[o.get("entitlementId")] = o.get("eligible")
    pairs, seen = [], set()
    for it in items:
        for k in (it.get("entitlements") or {}).get("keys") or []:
            if k.get("id") not in seen:
                seen.add(k.get("id"))
                pairs.append((it, k))
    copies = {}
    for it, k in pairs:
        copies.setdefault((k.get("title"), k.get("subTitle")), []).append(k)
    rank = {p: n for n, p in enumerate(prefer)}

    plan, skipped = [], []
    for it, k in pairs:
        if is_revealed(k):
            continue
        name = f"{k.get('title')} ({k.get('subTitle')}) [{k.get('keyIntegrationId')}]"
        if only and only.lower() not in f"{k.get('title')} {k.get('subTitle')}".lower():
            continue
        plat = k.get("keyIntegrationId") or ""
        sib = [c for c in copies[(k.get("title"), k.get("subTitle"))] if c is not k]
        reason = None
        if k.get("giftStatus") not in (None, "unassigned"):
            reason = f"gift ({k.get('giftStatus')})"
        elif k.get("expired"):
            reason = "expired"
        elif k.get("outOfStock"):
            reason = "out of stock"
        elif k.get("preOrdered"):
            reason = "pre-order"
        elif k.get("redeemable") is False:
            reason = "not redeemable"
        elif eligible.get(k.get("id")) is False:
            reason = "Choice pick not available (no picks left for that month)"
        elif any(is_revealed(c) for c in sib):
            reason = "other store's copy already claimed"
        elif plat not in platforms:
            reason = f"platform '{plat}' not enabled (keyless / needs account sign-in)"
        else:
            better = [c for c in sib if c.get("keyIntegrationId") in platforms
                      and rank.get(c.get("keyIntegrationId"), 99) < rank.get(plat, 99)]
            if better:
                reason = f"same game offered on {better[0].get('keyIntegrationId')}; revealing that copy instead"
        (skipped if reason else plan).append((name, reason) if reason else (it, k))

    # Old Choice months are "pick N of M": never let the script choose picks for you.
    # If a month has fewer picks left than planned games, skip them all (use --only).
    pick_group = {}
    for it in items:
        for g in it.get("redemptionGroups") or []:
            opts = g.get("options") or []
            left = (g.get("maxRedemptions") or 0) - sum(1 for o in opts if o.get("redeemed"))
            for o in opts:
                pick_group[o.get("entitlementId")] = (g.get("title"), left)
    wanted = {}
    for it, k in plan:
        if k["id"] in pick_group:
            wanted.setdefault(pick_group[k["id"]], []).append(k["id"])
    drop = set()
    for (title, left), ids in wanted.items():
        if len(ids) > left:
            drop.update(ids)
    keep = []
    for it, k in plan:
        if k["id"] in drop:
            title, left = pick_group[k["id"]]
            skipped.append((f"{k.get('title')} ({k.get('subTitle')}) [{k.get('keyIntegrationId')}]",
                            f"Choice month needs you to pick ({left} pick(s) left) -- choose with --only"))
        else:
            keep.append((it, k))
    return keep, skipped


def router_tree(key_id):
    """Next-Router-State-Tree header for /home/library/content/<id>, as the browser sends it."""
    leaf = ["__PAGE__", {}, None, None, 0]
    node = [["id", key_id, "d", None], {"children": leaf}, None, None, 0]
    node = ["content", {"children": node}, None, None, 0]
    node = ["library", {"children": node}, None, None, 4]
    node = ["home", {"children": node}, None, None, 8]
    node = ["(account)", {"children": node}, None, None, 8]
    node = ["(default)", {"children": node}, None, None, 8]
    tree = ["", {"children": node}, None, None, 24]
    return quote(json.dumps(tree, separators=(",", ":")), safe="()")


def reveal_one(s, action_id, k):
    """Call Humble's reveal action for one key, exactly as the browser does. PERMANENT.

    Captured from a real browser reveal (2026-12-05): POST to the key's own page
    /home/library/content/<id>, text/plain body [id, keyIntegrationId, "$undefined"],
    plus a Next-Router-State-Tree header. Posting to /home/library instead returns
    errorKind "sign_in_required".
    """
    url = f"{LIBRARY}/content/{k['id']}"
    body = json.dumps([k["id"], k["keyIntegrationId"], "$undefined"])
    r = s.post(url, data=body.encode(), timeout=60, headers={
        "Next-Action": action_id, "Accept": "text/x-component",
        "Content-Type": "text/plain;charset=UTF-8", "Origin": SITE, "Referer": url,
        "Next-Router-State-Tree": router_tree(k["id"]),
    })
    r.encoding = "utf-8"
    if r.status_code != 200:
        return {"success": False, "errorKind": f"HTTP {r.status_code}"}
    for line in r.text.splitlines():
        if line.startswith("1:"):
            if line[2:].startswith("E"):
                return {"success": False, "errorKind": "server error"}
            return json.loads(line[2:]) or {"success": False, "errorKind": "empty response"}
    return {"success": False, "errorKind": f"unexpected response {r.text[:100]!r}"}


def do_reveal(s, items, args):
    platforms = set(args.platforms.split(","))
    prefer = args.prefer.split(",")
    plan, skipped = plan_reveals(items, platforms, prefer, args.only)
    if args.limit:
        plan = plan[:args.limit]

    by_reason = {}
    for name, reason in skipped:
        by_reason.setdefault(reason, []).append(name)
    print("\nSkipped (will NOT be revealed):")
    for reason, names in sorted(by_reason.items(), key=lambda x: -len(x[1])):
        print(f"  {len(names):4d}  {reason}")
        if args.verbose:
            for n in names:
                print(f"          {n}")
    print(f"\nWill reveal {len(plan)} key(s):")
    for it, k in plan:
        exp = (k.get("redemptionExpiryDate") or "")[:10]
        exp = "" if exp.startswith("$") else exp  # "$undefined" = RSC placeholder
        print(f"  {k.get('title')}  ({k.get('subTitle')})  [{k.get('keyIntegrationId')}]"
              + (f"  expires {exp}" if exp else ""))
    if not plan or args.dry_run:
        print("\nDry run: nothing revealed." if args.dry_run else "\nNothing to reveal.")
        return
    print("\nRevealing is PERMANENT: a revealed key can no longer be sent as a Humble gift link.")
    if not args.yes:
        ans = input(f"Type 'reveal {len(plan)}' to continue: ").strip()
        if ans != f"reveal {len(plan)}":
            print("Cancelled; nothing revealed.")
            return

    action_id = find_action_id(s, REVEAL_ACTION, f"{LIBRARY}/content/{plan[0][1]['id']}")
    ok = failed = streak = 0
    try:
        for n, (it, k) in enumerate(plan, 1):
            res = reveal_one(s, action_id, k)
            if res.get("success") and not res.get("orderStatus"):
                k.setdefault("redemptionData", {})["keyFormatted"] = res.get("key")
                k["redeemedAt"] = dt.datetime.now(dt.timezone.utc).isoformat()
                ok += 1
                streak = 0
                print(f"  [{n}/{len(plan)}] {k.get('title')}: {res.get('key') or '(revealed, no key text returned)'}")
            else:
                failed += 1
                streak += 1
                print(f"  [{n}/{len(plan)}] {k.get('title')}: FAILED ({res.get('errorKind') or res.get('orderStatus') or res})")
                if streak >= 3:
                    print("Three failures in a row; stopping.")
                    break
            save_raw(items)
            time.sleep(2)
    except KeyboardInterrupt:
        print("\nInterrupted.")
    print(f"\nRevealed {ok}, failed {failed}.")


def write_csv(items):
    rows = build_rows(items)
    fields = ["Game", "Platform", "Bundle/Collection", "Expires", "Days left", "Status", "Revealed on", "Key"]
    with OUT.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    os.chmod(OUT, 0o600)
    return rows


def main():
    ap = argparse.ArgumentParser(description="Export (and optionally reveal) Humble Bundle keys.")
    ap.add_argument("--offline", action="store_true", help="re-parse raw/library.json, no network")
    ap.add_argument("--reveal", action="store_true", help="reveal unrevealed keys (PERMANENT; asks first)")
    ap.add_argument("--dry-run", action="store_true", help="with --reveal: only show the plan")
    ap.add_argument("--yes", action="store_true", help="with --reveal: skip the confirmation prompt")
    ap.add_argument("--only", metavar="TEXT", help="with --reveal: only keys whose game or bundle contains TEXT")
    ap.add_argument("--limit", type=int, metavar="N", help="with --reveal: reveal at most N keys")
    ap.add_argument("--platforms", default=DEFAULT_PLATFORMS, help=f"platforms allowed to reveal (default {DEFAULT_PLATFORMS})")
    ap.add_argument("--prefer", default=DEFAULT_PREFER, help=f"store preference when a game is offered on several (default {DEFAULT_PREFER})")
    ap.add_argument("-v", "--verbose", action="store_true", help="list every skipped key")
    args = ap.parse_args()
    if args.offline and args.reveal:
        ap.error("--reveal needs fresh data; don't combine with --offline")

    if args.offline:
        items = json.loads((RAW / "library.json").read_text())
    else:
        s, items = fetch()
        if args.reveal:
            do_reveal(s, items, args)
    rows = write_csv(items)

    unrevealed = [r for r in rows if r["Status"].startswith("unrevealed")]
    live = [r for r in unrevealed if "expired" not in r["Status"]]
    soon = [r for r in live if r["Days left"] != "" and 0 <= r["Days left"] <= 30]
    print(f"\n{len(rows)} keys from {len(items)} library items -> {OUT}")
    print(f"  unrevealed: {len(unrevealed)} ({len(live)} not expired)   "
          f"unrevealed & expiring within 30 days: {len(soon)}")
    for r in soon:
        print(f"   {r['Expires']}  {r['Game']}  ({r['Bundle/Collection']})")


if __name__ == "__main__":
    main()

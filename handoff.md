# Handoff: humble-keys
_Last updated: 2026-12-05 by Claude Opus 5.5 (Claude Code)_

Contributor notes for maintaining the script, especially when Humble changes its website. User-facing instructions are in `README.md`. All paths below are relative to the repo root.

## Goal
`humble_keys.py` exports every game key in a user's Humble Bundle library to `keys.csv`. Each row has the game, platform, bundle or Choice month, expiry date, status and the key if revealed. With `--reveal`, it can also reveal unrevealed keys in bulk, safely. "Done" means both keep working against Humble's current site.

## Current state
- **Working as of 2026-12-05:**
  - Export tested on a library of about 1,300 items (about 1,200 keys).
  - `--reveal` tested on single keys, first in a browser and then from the script.
- **Site background:** Humble rebuilt its site in late 2026 (Next.js, with Ory login at `auth.humblebundle.com`). The old `/api/v1/user/order` and `/api/v1/orders` endpoints return 404, and the old `_simpleauth_sess` cookie alone no longer logs you in.
- **Auth:**
  - The user pastes their full browser `Cookie:` header into `.env` as `HUMBLE_COOKIE=...`. The Ory session cookie is `ory_session_<slug>`.
  - `GET /api/auth/session-status` returns `{"status":"authenticated"}` when the cookie is valid.
- **Listing (`fetch_page()`):**
  - Calls the Next.js server action `filterUserLibrary`: a POST to `/home/library?page=N` with header `Next-Action: <id>`.
  - The body is multipart. It has fields `_1_<name>` (note the leading underscore) and a field `0` set to `[prevState, "$K1"]`.
  - `sort` must be `mostRecent`, `aToZ` or `zToA`. With an invalid value, the server silently ignores every field.
  - `limit=100` works.
  - Responses are RSC text; the result is on the line starting `1:`.
- **Old Choice months (Dec 2019 to Jan 2022):**
  - These come back as `entitlement-group` items with no keys.
  - `fetch_group_keys()` reads the keys and `redemptionGroups` (pick limits) from the RSC payload in `GET /home/library/group/<id>`.
- **Key fields used:**
  - `title`, `subTitle` (bundle or Choice month), `keyIntegrationId` (platform)
  - `redemptionData.keyFormatted` (the key) and `redemptionData.externalAccountName` (set for keyless redemptions)
  - `redeemedAt`, `redemptionExpiryDate`, `expired`, `giftStatus` (`unassigned`, `gifted` or `claimed`), `outOfStock`, `preOrdered`, `redeemable`
- **Reveal (`reveal_one()`):** this copies a real browser request captured from the site's Reveal button.
  - Calls the server action `redeemEntitlementAction`, POSTed to the key's own page `/home/library/content/<keyId>`.
  - Body is `text/plain` JSON: `["<keyId>","<keyIntegrationId>","$undefined"]`.
  - Headers: `Next-Action: <id>` and `Next-Router-State-Tree` (built by `router_tree()`).
  - Response is `1:{"success":true,"key":"..."}`, or `{"success":false,"errorKind":"..."}` on failure.
  - The third argument is a sign-in credential, which only keyless platforms use. The script never reveals those.
- **Reveal safety rules (`plan_reveals()`):**
  - Skip expired, gifted, out-of-stock, pre-order and non-redeemable keys.
  - Skip keyless platforms (anything not in `--platforms`).
  - Skip the other store's copy of a game that is already claimed.
  - When a game is offered on several stores and none is claimed, reveal only the store first in `--prefer`.
  - In old Choice months, skip every planned game if there are more of them than picks left (`maxRedemptions` minus redeemed).
  - Before revealing, the user must type `reveal N` (unless `--yes`).

## Next steps
1. When the script breaks after a Humble site update, see Gotchas for how to capture a real request and compare it.
2. Possible improvements:
   - A browser-based login helper, so users don't have to copy the cookie by hand.
   - Optional JSON or XLSX output.
   - Linking keyless platforms is out of scope (it needs an interactive sign-in).

## How to run / verify
- Install: `pip install -r requirements.txt` (Python 3.9+, `requests`).
- Cookie: in the browser's DevTools, go to Network, reload `/home/library`, click the first request, and under Request Headers copy the `Cookie` value. Put it in `.env` as `HUMBLE_COOKIE=<value>`.
- Export (read-only): `python3 humble_keys.py`
- Rebuild the CSV from saved data: `python3 humble_keys.py --offline`
- Show the reveal plan only: `python3 humble_keys.py --reveal --dry-run -v`
- Reveal one key: `python3 humble_keys.py --reveal --only "<game>" --limit 1`, then check the key on the website.
- Reveal all: `python3 humble_keys.py --reveal`
- Quick checks after code changes:
  - `--offline` still produces the same row count.
  - In `raw/library.json`, the number of unique item ids equals the library's `totalDocs`.

## Key files & locations
- `humble_keys.py` holds all logic: auth, action-ID discovery, listing, group scraping, CSV building, reveal planning and revealing.
- `README.md` is the user guide. `requirements.txt` lists dependencies. `LICENSE` is MIT.
- These files hold secrets or personal data and are gitignored (never commit them):
  - `.env`: the user's session cookie.
  - `raw/library.json`: raw library data, including keys.
  - `keys.csv`: the output.

## Decisions
- **Read-only by default.** Without `--reveal`, the script changes nothing on the account: it only makes GET requests and calls `filterUserLibrary`, which is a search.
- **Reveals are irreversible**, and a revealed key can't be gifted. So the script never chooses old-Choice picks or which store's copy to keep for the user. It asks for a typed confirmation and saves after every key.
- **Action IDs are discovered at runtime** by searching the page's JS chunks for `createServerReference("<id>", ..., "<actionName>")`. Ordinary redeploys change the IDs but not the names.
- **The cookie is pasted by hand.** The script never handles passwords or 2FA.

## Gotchas
- Item pages are `/home/library/content/<keyId>`; `/home/library/<id>` returns 404.
- Posting the reveal action to `/home/library` instead of the key's content page returns `errorKind: "sign_in_required"`, even with a valid cookie.
- Server-action responses are `text/x-component` with no charset. Set `r.encoding = "utf-8"`, or names get garbled ("CreedÂ®").
- RSC payloads use `"$undefined"` as a placeholder. Treat any string starting with `$` as missing (see `parse_dt()`).
- Recent Choice games are often offered on two stores (Steam plus Epic or GOG). After one is claimed, the other still appears as unrevealed; the CSV labels it `alternate store (claimed on X)`.
- **Fixing breakage after a site change:** capture the real request in browser DevTools and compare it with the code.
  - Listing: Network, Fetch/XHR, click library page 2, then the `library?page=2` POST, Payload, view source. Compare with `fetch_page()`.
  - Reveal: reveal one key on its page, take the POST to `/home/library/content/<id>`, and compare with `reveal_one()`.
  - Strip the `Cookie` header from anything you share.
- Session cookies expire. A 401 or 403, an HTML response, or `session-status` returning `anonymous` all mean the user needs to copy a fresh cookie.

## Open questions
- None.

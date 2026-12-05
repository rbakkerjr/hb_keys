# humble-keys

Export every game key in your Humble Bundle library to a spreadsheet (CSV). The list shows which bundle or Humble Choice month each key came from and when it expires. Optionally, the script can reveal your unrevealed keys in bulk.

Humble has no export button, and its old API was removed when the site was rebuilt in late 2026. This script logs in with your own browser session and reads your library the same way the Humble website does.

> **Unofficial.** Not affiliated with Humble Bundle. It uses Humble's internal website endpoints, which can change without notice. If the script suddenly stops working, Humble probably changed their site.

---

## What you get

`keys.csv`, sorted so keys expiring soonest are at the top:

| Column | Example |
|---|---|
| Game | Cuisineer |
| Platform | steam, gog, epic_keyless, generic, ... |
| Bundle/Collection | December 2026 Humble Choice |
| Expires | 2027-07-05 (blank if the key has no deadline) |
| Days left | 212 (negative if already expired) |
| Status | revealed, unrevealed, expired, gift link created, alternate store, ... |
| Revealed on | 2026-12-05 |
| Key | the key itself, if already revealed |

The run also prints a short summary, including any unrevealed keys that expire within 30 days.

## Requirements

- Python 3.9 or newer
- The `requests` package: `pip install -r requirements.txt`
- A desktop browser where you're logged in to humblebundle.com

## Setup

### 1. Get the files

```bash
git clone <this repo's URL>
cd humble-keys
pip install -r requirements.txt
```

### 2. Copy your login cookie

The script acts as you, using your browser's login. You give it your browser's cookie header once:

1. Log in at https://www.humblebundle.com and open https://www.humblebundle.com/home/library.
2. Press **F12** to open DevTools, then click the **Network** tab.
3. Reload the page (**F5**).
4. Click the first request in the list, named `library`.
5. Under **Headers → Request Headers**, find the line starting with **`Cookie:`**. Right-click its value and copy it. It's long, which is fine.
6. Create a file named `.env` in the `humble-keys` folder containing one line:

   ```
   HUMBLE_COOKIE=paste-the-whole-cookie-value-here
   ```

> ⚠️ **Treat this cookie like a password.** Anyone who has it is logged in as you on Humble. Never share your `.env` file, post it or commit it. The included `.gitignore` already keeps it out of git. The cookie expires eventually. When the script says you're not logged in, repeat these steps.

## Export your keys (read-only)

```bash
python3 humble_keys.py
```

This takes about a minute and only reads your library: nothing on your account changes. Open `keys.csv` in Excel, LibreOffice or Google Sheets.

The raw data is saved in `raw/library.json`. To rebuild the CSV without contacting Humble again:

```bash
python3 humble_keys.py --offline
```

## Reveal unrevealed keys (optional)

> ⚠️ **Revealing is permanent.** Once a key is revealed, it **can no longer be sent to a friend as a Humble gift link.** Give away anything you want to gift *before* using this.

**Always start with a dry run.** It shows exactly what would be revealed and what would be skipped, and changes nothing:

```bash
python3 humble_keys.py --reveal --dry-run
python3 humble_keys.py --reveal --dry-run -v    # also list every skipped key
```

Then try it on one key:

```bash
python3 humble_keys.py --reveal --only "Some Game Name" --limit 1
```

Reveal everything in the plan:

```bash
python3 humble_keys.py --reveal
```

Before doing anything, it lists every key it will reveal and asks you to type `reveal N`, where N is the number of keys. It reveals about one key every 2 seconds, prints each key as it goes and saves progress after every key. If you press Ctrl+C, keys already revealed are kept and nothing is lost.

### What the script will *not* reveal

It never makes a choice that's yours to make:

- **Expired keys, keys you've gifted, out-of-stock items and pre-orders.**
- **The other copy of a game you've already claimed.** Many Choice games are offered on two stores, e.g. Steam *or* Epic. If you already claimed one, the other is left alone.
- **The less-preferred store, when you haven't claimed either copy yet.** It reveals the copy on your preferred store (Steam by default) and skips the other. Change the order with `--prefer gog,steam`.
- **Old Humble Choice months (2019–2022) where you still have picks to choose.** Those months let you claim N of M games. If a month has more unrevealed games than picks left, the script skips them all instead of picking for you. Reveal the ones you want by name with `--only "Exact Game Name"`.
- **"Keyless" platforms** such as Epic keyless, Battle.net keyless and Rockstar. These connect straight to your store account through a sign-in, so use the Humble website for those.

### All options

| Option | What it does |
|---|---|
| `--offline` | Rebuild `keys.csv` from `raw/library.json` without contacting Humble |
| `--reveal` | Reveal unrevealed keys (asks for confirmation) |
| `--dry-run` | With `--reveal`: only show the plan |
| `--only TEXT` | With `--reveal`: only keys whose game *or bundle* name contains TEXT, e.g. `--only "March 2025"` |
| `--limit N` | With `--reveal`: reveal at most N keys |
| `--yes` | With `--reveal`: skip the "type reveal N" prompt (be careful) |
| `--prefer LIST` | Store preference when a game is offered on several, e.g. `steam,gog,epic` |
| `--platforms LIST` | Which platforms may be revealed (default: `steam,gog,origin,generic,external_key,blizzard,uplay`) |
| `-v`, `--verbose` | List every skipped key and the reason |

## Files

| File | What it is | Share it? |
|---|---|---|
| `humble_keys.py` | The script | ✅ |
| `README.md`, `requirements.txt`, `.gitignore` | Project files | ✅ |
| `.env` | **Your login cookie** | ❌ Never |
| `keys.csv` | **Your keys** | ❌ No |
| `raw/` | **Raw library data, including your keys** | ❌ No |

## Troubleshooting

| Message | Fix |
|---|---|
| `No HUMBLE_COOKIE in .env` | Create `.env` as described in Setup, step 2. |
| `Not logged in: cookie expired?` | Copy a fresh `Cookie` header from your browser into `.env`. |
| `Could not find the filterUserLibrary action...` or `...redeemEntitlementAction...` | Humble changed their website. The script needs updating. |
| A reveal prints `FAILED (sign_in_required)` | Re-copy your cookie. If that doesn't help, Humble probably changed how reveals work. |
| A reveal prints `FAILED (account_not_linked)` | That platform needs your store account linked on Humble's website. |
| Game names look garbled (`Ã©`, `Â®`) | Open the CSV as UTF-8. In Excel, use *Data → From Text/CSV* and choose UTF-8. |

## How it works (for the curious)

Humble's library page (a Next.js app) loads data through "server actions" called from the browser:

- **Listing:** the `filterUserLibrary` server action, called page by page. Older Choice months (2019–2022) are groups whose keys are read from their group page, `/home/library/group/<id>`.
- **Revealing:** the `redeemEntitlementAction` server action, posted to the key's own page `/home/library/content/<id>`, exactly as the Reveal button does.

The script finds the current ID of each action in Humble's page JavaScript, so ordinary site updates don't break it. It never handles your password, only the session cookie you give it.

## Disclaimer

Use at your own risk. This is a personal tool for managing your own library; please don't hammer Humble's servers. The script pauses between requests on purpose.

# Getting started (no coding experience needed)

This guide gets you from a fresh Mac or Windows computer to your first crawl.
You'll copy and paste a handful of commands — you don't need to understand the
code. Follow it top to bottom.

> **What this tool does:** it visits the pages of a website and produces a
> spreadsheet (`.xlsx`) with one row per page — status code, title, meta
> description, headings, canonical, indexability, duplicate-content flags, and
> more. Optionally it can also render pages like Google does and write a
> full technical-SEO audit report.

> **You do _not_ need to be a developer.** No code editor (like VS Code), no
> GitHub account, and no Claude Code or AI assistant required — everything
> below is copy-and-paste into a single window (the **Terminal**). The only
> things you'll install are Python and this project's free helper packages,
> both walked through step by step below. _(The `CLAUDE.md` file you may notice
> in the folder is only for people using the Claude Code assistant — you can
> ignore it.)_ If you'd _like_ the friendlier **GitHub Desktop** app or the
> **VS Code** editor anyway, the short optional section just below shows the
> easy way to install them.

---

## Optional — install GitHub Desktop & VS Code (if you don't have them yet)

You **don't need these** to follow this guide. But some people prefer the
**GitHub Desktop** app (download and update the project by clicking, instead of
typing commands) and **Visual Studio Code** (a free, friendly editor for
opening and reading the files). Here's the quick way to get them.

### macOS — command line

The easiest way on a Mac is **Homebrew**, a free installer for command-line
tools. Install it once by pasting this **whole line** into Terminal and pressing
Enter (it will ask for your Mac password and take a few minutes):

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

Then install the two apps with a single command:

```bash
brew install --cask github visual-studio-code
```

- `github` → the **GitHub Desktop** app
- `visual-studio-code` → the **VS Code** editor

You can also install the command-line **Git** and **GitHub CLI** that the rest
of this guide can use:

```bash
brew install git gh
```

Check they worked:

```bash
git --version
```

### Windows — command line

Windows 10/11 include **winget**. In PowerShell:

```powershell
winget install --id GitHub.GitHubDesktop -e
winget install --id Microsoft.VisualStudioCode -e
winget install --id Git.Git -e
```

### Or just download them (any computer, no command line)

- GitHub Desktop — <https://desktop.github.com>
- Visual Studio Code — <https://code.visualstudio.com>
- Git (Windows installer) — <https://git-scm.com/download/win>

> **Using GitHub Desktop instead of commands?** In **Step 3** below you can use
> **File → Clone repository** and paste the project address, rather than running
> `git clone` yourself. Everything after that is the same.

---

## Part 1 — One-time setup

You only do this once per computer. It takes ~10 minutes.

### Step 1. Install Python (version 3.11 or newer)

**Mac**
1. Go to <https://www.python.org/downloads/macos/>.
2. Download the latest **macOS 64-bit universal2 installer** and run it
   (double-click, click through Continue/Agree/Install).
3. When it finishes, you're done. (Mac has an old Python built in — installing
   from python.org gives you a current one.)

**Windows**
1. Go to <https://www.python.org/downloads/windows/>.
2. Download the latest **Windows installer (64-bit)** and run it.
3. **Important:** on the first screen, tick the box **“Add python.exe to
   PATH”** at the bottom, *then* click **Install Now**. (If you miss this, the
   commands below won't be found.)

### Step 2. Open a terminal

This is the window where you'll paste commands.

- **Mac:** press `Cmd + Space`, type **Terminal**, press Enter.
- **Windows:** press the Start button, type **PowerShell**, press Enter.

Check Python is installed by pasting this and pressing Enter:

- **Mac:** `python3 --version`
- **Windows:** `python --version`

You should see something like `Python 3.12.x`. If you see an error, redo Step 1
(on Windows, make sure you ticked “Add to PATH”).

### Step 3. Download the project, then go into its folder

You need the project files on your computer. Pick **one** of the two ways below.

**Way 1 — `git clone` (recommended).** This also makes it easy to get updates
later.

First, check whether Git is installed by pasting `git --version` and pressing
Enter. If you see a version number, skip ahead to the clone command. If you see
an error:
- **Mac:** paste `xcode-select --install` and click **Install** in the popup
  (this gives you Git). Then close and reopen Terminal.
- **Windows:** download and run the installer from <https://git-scm.com/download/win>,
  clicking **Next** through the defaults. Then close and reopen PowerShell.

Now download the project into your Documents folder:

- **Mac:**
  ```bash
  cd ~/Documents
  git clone https://github.com/Addy0-com/free-open-technical-SEO-crawler.git
  cd free-open-technical-SEO-crawler
  ```
- **Windows (PowerShell):**
  ```powershell
  cd $HOME\Documents
  git clone https://github.com/Addy0-com/free-open-technical-SEO-crawler.git
  cd free-open-technical-SEO-crawler
  ```

To get the latest version in future, run `git pull` from inside the folder.

**Way 2 — Download a ZIP (no Git needed).**
1. Open <https://github.com/Addy0-com/free-open-technical-SEO-crawler> in your browser.
2. Click the green **Code** button → **Download ZIP**.
3. Unzip it (double-click on Mac; right-click → Extract All on Windows). You'll
   get a folder named `free-open-technical-SEO-crawler-main`.
4. Move into it in the terminal — type `cd ` (with a space), then drag the
   unzipped folder from Finder/Explorer into the terminal window (it pastes the
   correct path), and press Enter.

> Whichever way you used, the rest of this guide assumes your terminal is now
> **inside the project folder**. Your prompt should show that folder's name. You
> can confirm the files are there with `ls` (Mac) or `dir` (Windows) — you
> should see `crawler.py` and `requirements.txt`.

### Step 4. Create a private workspace and install the tool

Paste these **one line at a time**, pressing Enter after each and waiting for it
to finish.

**Mac**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

**Windows (PowerShell)**
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

> If Windows blocks the second line with a message about “running scripts is
> disabled”, paste this once, press Enter, type `Y`, then re-run the line:
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

After the third line finishes downloading, the basic crawler is ready.

### Step 5 (optional). Enable the full audit / “render like Google” features

Only needed if you want Core Web Vitals, the JavaScript-rendering check, or the
HTML audit report (the `--render` option later). Skip it for a plain crawl.

```
python -m playwright install chromium
```

This downloads a headless browser (~200 MB), once.

---

## Part 2 — Run your first crawl

**Every time you open a new terminal**, go back into the project folder and
re-activate the workspace first:

- **Mac:** `cd ~/Documents/free-open-technical-SEO-crawler` then `source .venv/bin/activate`
- **Windows:** `cd $HOME\Documents\free-open-technical-SEO-crawler` then `.venv\Scripts\Activate.ps1`

You'll know it worked when the line starts with `(.venv)`.

There are two ways to choose which pages get crawled.

### Option A — Auto-discover from a homepage (spider mode)

Best when you want the **whole site**. You give it one homepage URL and it
follows links from there, finding every internal page on that domain
(`example.com` and its subdomains), and labels each one Indexable or not.

Replace the URL with the site you want, keep the rest the same:

```
python crawler.py --mode spider --seed https://www.example.com/ --output my-crawl.xlsx
```

Useful add-ons (optional):
- `--max-pages 500` — stop after 500 pages (good for a first test on a big site).
- `--rate 2` is not used in spider mode; instead `--concurrency 8` controls speed.

### Option B — A specific list of URLs you paste in (list mode)

Best when you already know the exact pages (e.g. an export from another tool).

1. Make a plain text file named `urls.txt` in the project folder, with **one
   URL per line**:
   ```
   https://www.example.com/
   https://www.example.com/about
   https://www.example.com/pricing
   ```
   (A one-column `.csv` works too — just one URL per line. Blank lines and lines
   starting with `#` are ignored.)
2. Run:
   ```
   python crawler.py --mode list --input urls.txt --output my-crawl.xlsx
   ```

### Option C — A full technical-SEO audit with a report (optional)

Adds the render pass (needs Step 5 done) and writes a shareable HTML report
alongside the spreadsheet. Works with either mode:

```
python crawler.py --mode spider --seed https://www.example.com/ \
  --output my-crawl.xlsx --render --report-html my-report.html
```

> Rendering is slow (5–15 seconds per page) and runs the page's JavaScript for
> real (it will fire analytics). By default it only renders a sample of 20
> pages — see `docs/audit.md` to change that. Prefer a staging site if you can.

---

## Part 3 — Find and open your results

The files appear **in the project folder** (the one you `cd`'d into):

- `my-crawl.xlsx` — open in **Excel**, Apple **Numbers**, or **Google Sheets**.
  Each row is a page; the first sheet (`internal_all`) has everything. In spider
  mode you also get `inlinks`, `outlinks_external`, and `redirects` sheets.
- `my-report.html` (if you used Option C) — double-click to open in your web
  browser. It's a single self-contained file, safe to email.

If the crawl is interrupted (you close the laptop, lose Wi-Fi), just run the
**exact same command again** — it picks up where it left off.

---

## What's in the project folder

You don't need to open any of these — but if you're curious what you downloaded:

| Item | What it is |
|---|---|
| `crawler.py` | The program you run (the commands in this guide). |
| `GETTING-STARTED.md` | This guide. |
| `README.md` | Full reference for every option and output column. |
| `docs/` | Extra guides — playbooks, the audit checklist, Google-API setup. |
| `docs/sample-reports/` | Example finished reports, so you can see what output looks like before you run anything. |
| `examples/` | Small optional scripts (e.g. auditing nav/footer links). |
| `seo_crawler/` | The engine that powers the crawler. You won't need to touch this. |
| `.env.example` | A template for optional settings (copy to `.env` only if you use Shopify auth or save an API key). |

Anything you create by running the tool (`.xlsx`, `.csv`, report files) appears
in this same folder and is ignored by Git, so you can't accidentally commit it.

---

## Part 4 (optional) — Connect Google for exact PageSpeed scores

The crawler measures Core Web Vitals on its own, but you can optionally connect
a **free Google PageSpeed Insights** key so the numbers match Google's own
pagespeed.web.dev exactly. **This is optional — skip it if you don't need it.**

**Why bother?** Core Web Vitals (how fast and stable a page feels to real
visitors) are one of the things Google uses to rank pages — its “page
experience” signals. Connecting this key means your report shows the exact
scores Google sees, so you know which pages are helping or hurting your
rankings. Background reading:
[Google — Core Web Vitals & page experience](https://developers.google.com/search/docs/appearance/page-experience).

You only need a free Google API key:

1. Go to <https://console.cloud.google.com/> and sign in with a Google account.
2. Create a project (top bar → **Select a project** → **New Project** → give it
   any name → **Create**).
3. In the search bar at the top, type **PageSpeed Insights API**, open it, and
   click **Enable**.
4. Go to **APIs & Services → Credentials → Create Credentials → API key**.
   Copy the key it shows you (a long string of letters and numbers).

Then use it in either of two ways:

- **Quick way — paste it on the command:**
  ```
  python crawler.py --mode spider --seed https://www.example.com/ \
    --output my-crawl.xlsx --render --psi-key PASTE_YOUR_KEY_HERE
  ```
- **Save it once — so you don't paste it every time:** open the `.env` file in
  the project folder (create it by copying `.env.example` if it isn't there),
  find the line `# PSI_API_KEY=`, remove the `#`, and put your key after the
  `=`:
  ```
  PSI_API_KEY=your_key_here
  ```
  Now you can run with just `--render` and it'll use the key automatically.

> There's a second free key, **CrUX** (`--crux-key` / `CRUX_API_KEY`), which
> pulls in *real visitor* speed data from Google Chrome users — useful for
> seeing how your site performs for actual people, not just lab tests. A full
> list of optional connectors, **what each one does for your SEO** (user
> experience, crawlability, indexing), and links to Google's official docs is
> in `README.md` → “Optional API keys & connectors”. Deeper setup and quotas
> are in `docs/google-apis.md`.

---

## Quick reference

| You want to… | Command |
|---|---|
| Crawl a whole site from its homepage | `python crawler.py --mode spider --seed https://www.example.com/ --output my-crawl.xlsx` |
| Crawl a fixed list of URLs | `python crawler.py --mode list --input urls.txt --output my-crawl.xlsx` |
| Crawl from a sitemap | `python crawler.py --mode sitemap --sitemap https://www.example.com/sitemap.xml --output my-crawl.xlsx` |
| Add the full audit + HTML report | add `--render --report-html my-report.html` to any of the above |
| Limit a big site for a first test | add `--max-pages 500` |

Full flag reference and output-column meanings: **`README.md`**.
Audit-pipeline details (what `--render` checks, scoring): **`docs/audit.md`**.
Ready-made recipes for a specific goal (full audit, find duplicate content,
check a migration kept its redirects, sitemap coverage, what to fix first):
**[`docs/playbooks.md`](docs/playbooks.md)**.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `command not found: python3` (Mac) / `'python' is not recognized` (Windows) | Python isn't installed or not on PATH — redo Part 1 Step 1. On Windows, re-run the installer and tick “Add python.exe to PATH”. |
| `pip: command not found` | You skipped activating the workspace. Re-run the `activate` line from Part 2. |
| The prompt doesn't show `(.venv)` | Run the activate line again (Mac: `source .venv/bin/activate`, Windows: `.venv\Scripts\Activate.ps1`). |
| Windows: “running scripts is disabled” | Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, type `Y`, then retry. |
| `--render` errors about a browser | You skipped Part 1 Step 5. Run `python -m playwright install chromium`. |
| Lots of pages show status `429` | The site is rate-limiting you. Add `--concurrency 2` (spider) or `--rate 0.5` (list/sitemap) to slow down. |

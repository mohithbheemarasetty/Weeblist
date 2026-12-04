# 📚 weeblist — a Discord bot for manga / anime / manhwa / manhua lists

Each member keeps their own list of titles with a personal **/10 rating** and an
optional short note. Other members can **upvote ⬆️ / downvote ⬇️** anyone's
picks. `/list` shows one person's list; `/list` with no user shows the
**consolidated server list** ranked by community votes.

## Commands

| Command | What it does |
|---|---|
| `/add` | Opens a **popup form** — type the title, your /10 rating, and an optional note — then a **tag picker** for status + genres |
| `/edit title` | Opens the same form **pre-filled** so you can change an entry (tags included) |
| `/remove title` | Delete one of your entries |
| `/list [user]` | Browse a user's list — or the whole server's list if no user is given |
| `/vote entry` | Type any title, pick it from the suggestions, and ⬆️/⬇️ vote — the quickest way to vote when the list is long |
| `/help` | Quick reference |

Each page of a list shows up to **10 entries** (set `PAGE_SIZE` in `.env`, max 25),
with each entry's owner, ⭐ rating, and ⬆️/⬇️ tally. Inside a list:

- **◀ ▶** page through entries (or click the **Page x/y** button to jump to a page)
- **Sort by…** reorders the list: most votes, highest rating, recently updated, or A→Z
  (server lists default to votes; a personal list defaults to rating)
- **🔍 Search** filters the list by title
- pick an entry from the top **dropdown** to open it:
  - someone else's → **⬆️ / ⬇️ vote** (same arrow again removes your vote; you can't vote on your own)
  - your own → **✏️ Edit / 🗑️ Delete**

### Status & genre tags

After the add/edit form, a private **tag picker** appears:

- **Status** — one of 📖 Running, ✅ Completed, ⏸️ Hiatus, 🚮 Dropped, ❌ Cancelled
  (new entries default to Running)
- **Genres** — pick any number from mainstream presets (Action, Comedy, Isekai,
  Murim, Sci-Fi, Slice of Life, …), and **➕ Custom genre** lets you type your
  own tags (comma-separated for several at once)

Every change saves instantly and updates the public entry card live; hit
**Done** when you're happy. The status emoji and genres also show up on each
entry's line in `/list`.

A title is unique **per person, per list**: you can't add the same title twice in
the same list, but two different people can each have their own entry for it, and
the same title can also live in a different list (e.g. a manga *and* its anime).

### Separate lists per channel

Set `MANGA_CHANNEL` and `SCREEN_CHANNEL` in `.env` to the IDs of two channels
(right-click a channel → **Copy Channel ID**, with Developer Mode on). Then:

- the **manga channel** has its own manga/manhwa/manhua list,
- the **shows/movies channel** has its own separate list,
- commands automatically act on the list for whichever channel you run them in,
- and the bot only responds in those two channels (so it doubles as a restriction).

Leave both blank to use a single shared list everywhere (the default). Your existing
entries are kept in the **manga** list automatically.

---

## One-time setup

### 1. Create the bot in Discord

1. Go to <https://discord.com/developers/applications> → **New Application**, name it.
2. Open the **Bot** tab → **Reset Token** → **Copy** the token. Keep it secret —
   this is the only sensitive value in the whole project.
3. You do **not** need to enable any "Privileged Gateway Intents". Leave them off.
   (The bot only uses slash commands, so it never reads message content.)

### 2. Invite the bot to your server

1. **OAuth2** tab → **URL Generator**.
2. Under **Scopes** tick: `bot` and `applications.commands`.
3. Under **Bot Permissions** tick only: **View Channels**, **Send Messages**,
   **Embed Links**, **Read Message History**. (No admin, no kick/ban — minimal.)
4. Copy the generated URL, open it, and add the bot to your server.

### 3. Run it on your PC (Windows)

Open PowerShell in this folder (`E:\new\weeblist`) and run:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Then open `.env` in a text editor and paste your token after `DISCORD_TOKEN=`.
(Optional: paste your server ID after `GUILD_ID=` so commands appear instantly.)

Start the bot:

```powershell
python bot.py
```

You should see `Logged in as ... Ready.`. In Discord, type `/` in your server and
the commands appear. The bot stays online **only while this window is running** —
close it and the bot goes offline (your data is safely kept in `weeblist.db`).

> If `Activate.ps1` is blocked, run once:
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` then try again.

---

## Making it run 24/7 later (free options)

Your data lives in `weeblist.db` and your secret in `.env`, so moving hosts just means
copying this folder. Good free, always-on choices:

- **An old laptop / Raspberry Pi you own** — most private, fully free. Same steps as
  above (use `python3` and `source .venv/bin/activate` on Linux).
- **Oracle Cloud "Always Free" VM** — a genuinely free 24/7 Linux server.

Whatever you pick: keep `.env` private, and never commit it (the `.gitignore` here
already blocks it).

## Privacy & safety notes

- The bot stores only what people type into lists (titles, ratings, notes). No
  passwords, no personal data.
- It requests **no privileged intents**, so it cannot read normal chat messages.
- It runs with **minimal permissions** — it can't manage, kick, or ban anyone.
- A Discord bot talks only to Discord's API; it has **no access to anyone's device**.

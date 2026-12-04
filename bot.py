"""Manga / anime / manhwa / manhua list-tracker Discord bot.

Slash commands:
  /add     – add a title to YOUR list with a /10 rating, an optional note,
             then pick a status + genre tags (with custom genres)
  /edit    – change the rating, note, or tags on one of your entries
  /remove  – delete one of your entries
  /list    – browse a user's list, or the whole server's list if no user given
  /help    – quick reference

Lists are interactive: each entry is shown as a card you can page through, and
anyone (except the owner) can upvote ⬆️ or downvote ⬇️ it.
"""

import os

import discord
from discord import app_commands
from dotenv import load_dotenv

import db

load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = os.getenv("GUILD_ID")  # optional: set for instant command updates while testing

MAX_TITLE = 100
MAX_NOTE = 150
ACCENT = 0x5865F2  # Discord blurple

# How many entries to show per page in /list. Configurable via .env; capped at
# 25 because a Discord dropdown can hold at most 25 options.
PAGE_SIZE = max(1, min(25, int(os.getenv("PAGE_SIZE", "10"))))


# --- categories (separate lists per channel) -----------------------------

# Each channel maps to its own list. Set the channel IDs in .env. If neither is
# set, the bot works everywhere as a single shared list (backward compatible).
CATEGORY_LABELS = {
    "manga": "Manga / Manhwa / Manhua",
    "screen": "Shows & Movies",
}


def _int_env(name):
    raw = os.getenv(name, "").strip()
    return int(raw) if raw.isdigit() else None


CHANNEL_TO_CATEGORY = {}
if _int_env("MANGA_CHANNEL"):
    CHANNEL_TO_CATEGORY[_int_env("MANGA_CHANNEL")] = "manga"
if _int_env("SCREEN_CHANNEL"):
    CHANNEL_TO_CATEGORY[_int_env("SCREEN_CHANNEL")] = "screen"


def resolve_category(interaction):
    """Return the list (category) that applies in this channel, or None if the
    channel isn't one of the configured ones. With nothing configured, the bot
    behaves as a single shared list everywhere."""
    if not CHANNEL_TO_CATEGORY:
        return "manga"
    parent_id = getattr(interaction.channel, "parent_id", None)
    return CHANNEL_TO_CATEGORY.get(interaction.channel_id) or CHANNEL_TO_CATEGORY.get(parent_id)


def wrong_channel_message():
    where = " or ".join(f"<#{cid}>" for cid in CHANNEL_TO_CATEGORY)
    return f"📚 Please use weeblist in {where}."


def fmt_rating(r):
    """8.0 -> '8', 8.5 -> '8.5'."""
    r = float(r)
    return str(int(r)) if r.is_integer() else f"{r:.1f}"


# --- tags: status + genres -------------------------------------------------

STATUS_LABELS = {
    "running": "📖 Running",
    "completed": "✅ Completed",
    "hiatus": "⏸️ Hiatus",
    "dropped": "🚮 Dropped",
    "cancelled": "❌ Cancelled",
}
STATUS_EMOJI = {
    "running": "📖", "completed": "✅", "hiatus": "⏸️", "dropped": "🚮", "cancelled": "❌",
}

# Mainstream genre presets shown in the tag picker. Users can also add their
# own via the "custom genre" button. Keep this list at 20 or fewer so there is
# room for custom tags in the same 25-option dropdown.
PRESET_GENRES = [
    "Action", "Adventure", "Comedy", "Drama", "Fantasy", "Horror",
    "Isekai", "Martial Arts", "Murim", "Mystery", "Psychological",
    "Regression", "Romance", "Sci-Fi", "Slice of Life", "Sports",
    "Supernatural", "System / Dungeon", "Thriller", "Tragedy",
]
MAX_GENRE_OPTIONS = 25  # hard Discord limit per dropdown


def fmt_genres(genres):
    return " · ".join(genres)


def entry_card_embed(*, title, rating, note, user_id, up=0, down=0,
                     status="running", genres=None):
    """The full 'card' for one entry — reused by the entry detail view and by
    the public add/edit announcement so they always look identical."""
    embed = discord.Embed(title=title, color=ACCENT)
    embed.add_field(name="Owner", value=f"<@{user_id}>", inline=True)
    embed.add_field(name="Rating", value=f"⭐ {fmt_rating(rating)} / 10", inline=True)
    embed.add_field(name="Votes", value=f"⬆️ {up}   ⬇️ {down}   ·   net {up - down:+d}", inline=True)
    embed.add_field(name="Status", value=STATUS_LABELS.get(status, status), inline=True)
    if genres:
        embed.add_field(name="🏷️ Genres", value=fmt_genres(genres)[:1024], inline=True)
    if note:
        embed.add_field(name="💬 Note", value=note, inline=False)
    return embed


# --- persistent vote buttons (for the public add/edit announcement) -------

class VoteButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"weeblist:vote:(?P<value>-?1):(?P<entry_id>\d+)",
):
    """An ⬆️/⬇️ button that lives on a public announcement message.

    The entry id is baked into the button's custom_id, and the view is built
    with timeout=None, so these keep working forever — even after the bot is
    restarted — because discord.py re-creates the button from its custom_id via
    `from_custom_id` whenever an old message's button is clicked.
    """

    def __init__(self, value, entry_id, count=0):
        self.value = value          # +1 for upvote, -1 for downvote
        self.entry_id = entry_id
        super().__init__(
            discord.ui.Button(
                emoji="⬆️" if value == 1 else "⬇️",
                label=str(count),
                style=discord.ButtonStyle.success if value == 1 else discord.ButtonStyle.danger,
                custom_id=f"weeblist:vote:{value}:{entry_id}",
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(int(match["value"]), int(match["entry_id"]))

    async def callback(self, interaction):
        entry = await db.get_entry(self.entry_id, interaction.guild_id)
        if entry is None:
            await interaction.response.send_message(
                "That entry no longer exists.", ephemeral=True
            )
            return
        if interaction.user.id == entry["user_id"]:
            await interaction.response.send_message(
                "You can't vote on your own entry 🙂", ephemeral=True
            )
            return
        await db.toggle_vote(self.entry_id, interaction.user.id, self.value)
        up, down = await db.vote_counts(self.entry_id)
        embed = entry_card_embed(
            title=entry["title"], rating=entry["rating"], note=entry["note"],
            user_id=entry["user_id"], up=up, down=down,
            status=entry["status"], genres=entry["genres"],
        )
        # edit_message leaves the "**Name** added an entry:" content untouched
        await interaction.response.edit_message(
            embed=embed, view=vote_buttons(self.entry_id, up, down)
        )


def vote_buttons(entry_id, up, down):
    """A never-expiring view holding the ⬆️/⬇️ buttons for one entry."""
    view = discord.ui.View(timeout=None)
    view.add_item(VoteButton(1, entry_id, up))
    view.add_item(VoteButton(-1, entry_id, down))
    return view


# --- the interactive list view ------------------------------------------

def _note_snippet(note, limit=80):
    if not note:
        return None
    note = note.replace("\n", " ")
    return note if len(note) <= limit else note[: limit - 1] + "…"


# Sort modes offered in the list. Each label is what users see in the dropdown.
SORT_LABELS = {
    "votes": "⬆️ Most votes",
    "rating": "⭐ Highest rating",
    "updated": "🕒 Recently updated",
    "title": "🔤 Title A→Z",
}


def apply_sort(entries, mode):
    """Return entries sorted by `mode`. Uses stable sorts applied least- to
    most-significant so tie-breakers work without juggling mixed directions."""
    es = list(entries)
    if mode == "rating":
        es.sort(key=lambda e: e["title"].lower())
        es.sort(key=lambda e: e["up"] - e["down"], reverse=True)
        es.sort(key=lambda e: e["rating"], reverse=True)
    elif mode == "updated":
        es.sort(key=lambda e: e["title"].lower())
        es.sort(key=lambda e: e["updated_at"] or "", reverse=True)
    elif mode == "title":
        es.sort(key=lambda e: e["title"].lower())
    else:  # "votes" (default)
        es.sort(key=lambda e: e["title"].lower())
        es.sort(key=lambda e: e["rating"], reverse=True)
        es.sort(key=lambda e: e["up"] - e["down"], reverse=True)
    return es


class ListView(discord.ui.View):
    """A paginated list. Each page shows up to PAGE_SIZE entries in the embed,
    plus a dropdown to open any entry (to vote on it, or edit it if it's yours),
    page navigation, and a search button.

    `fetcher` is an async callable returning the current entries — it's re-run
    after every vote/edit so counts and contents stay fresh.
    """

    def __init__(self, entries, label, fetcher, *, show_owner=True, sort_mode="votes"):
        super().__init__(timeout=300)
        self.label = label
        self.fetcher = fetcher
        self.show_owner = show_owner
        self.sort_mode = sort_mode
        self.entries = apply_sort(entries, sort_mode)
        self.page = 0
        self.message = None
        self._sync()

    @property
    def pages(self):
        return max(1, (len(self.entries) + PAGE_SIZE - 1) // PAGE_SIZE)

    def _page_slice(self):
        start = self.page * PAGE_SIZE
        return start, self.entries[start:start + PAGE_SIZE]

    def _build_embed(self):
        start, page_entries = self._page_slice()
        lines = []
        for offset, e in enumerate(page_entries):
            n = start + offset + 1
            owner = f"  ·  by <@{e['user_id']}>" if self.show_owner else ""
            status = STATUS_EMOJI.get(e["status"], "")
            lines.append(
                f"**{n}. {e['title']}** {status} — ⭐ {fmt_rating(e['rating'])}/10"
                f"  ·  ⬆️ {e['up']} ⬇️ {e['down']}{owner}"
            )
            extras = []
            if e["genres"]:
                shown = e["genres"][:4]
                more = "…" if len(e["genres"]) > 4 else ""
                extras.append(f"🏷️ {', '.join(shown)}{more}")
            snippet = _note_snippet(e["note"])
            if snippet:
                extras.append(f"*{snippet}*")
            if extras:
                lines.append("┕ " + "  ·  ".join(extras))
        embed = discord.Embed(
            title=f"📚 {self.label}",
            description="\n".join(lines) if lines else "Nothing here yet.",
            color=ACCENT,
        )
        total = len(self.entries)
        embed.set_footer(
            text=f"Page {self.page + 1}/{self.pages}  ·  "
            f"{total} entr{'y' if total == 1 else 'ies'}  ·  sorted by {SORT_LABELS[self.sort_mode]}"
        )
        return embed

    def _sync(self):
        """Rebuild all components for the current page."""
        self.clear_items()
        start, page_entries = self._page_slice()

        # Row 1 — open an entry
        if page_entries:
            select = discord.ui.Select(placeholder="Open an entry…", min_values=1, max_values=1)
            for offset, e in enumerate(page_entries):
                n = start + offset + 1
                select.add_option(
                    label=f"{n}. {e['title']}"[:100],
                    value=str(e["id"]),
                    description=f"⭐ {fmt_rating(e['rating'])} · ⬆️{e['up']} ⬇️{e['down']}"[:100],
                )
            select.callback = self._on_select
            self.add_item(select)

        # Row 2 — sort selector
        sort_select = discord.ui.Select(placeholder="Sort by…", min_values=1, max_values=1)
        for mode, label in SORT_LABELS.items():
            sort_select.add_option(label=label, value=mode, default=(mode == self.sort_mode))
        sort_select.callback = self._on_sort
        self.add_item(sort_select)

        # Row 3 — navigation: prev, clickable page counter (jump), next, search
        prev_btn = discord.ui.Button(
            emoji="◀", style=discord.ButtonStyle.secondary, disabled=self.page <= 0
        )
        jump_btn = discord.ui.Button(
            label=f"Page {self.page + 1}/{self.pages}",
            style=discord.ButtonStyle.secondary,
            disabled=self.pages <= 1,
        )
        next_btn = discord.ui.Button(
            emoji="▶", style=discord.ButtonStyle.secondary, disabled=self.page >= self.pages - 1
        )
        search_btn = discord.ui.Button(emoji="🔍", label="Search", style=discord.ButtonStyle.primary)
        prev_btn.callback = self._on_prev
        jump_btn.callback = self._on_jump
        next_btn.callback = self._on_next
        search_btn.callback = self._on_search
        self.add_item(prev_btn)
        self.add_item(jump_btn)
        self.add_item(next_btn)
        self.add_item(search_btn)

    async def start(self, interaction, *, ephemeral=False):
        await interaction.response.send_message(
            embed=self._build_embed(), view=self, ephemeral=ephemeral
        )
        self.message = await interaction.original_response()

    async def refresh(self):
        """Re-pull entries and re-render the message in place (after a vote/edit)."""
        if not self.message:
            return
        try:
            self.entries = apply_sort(await self.fetcher(), self.sort_mode)
            if self.page >= self.pages:
                self.page = self.pages - 1
            self._sync()
            await self.message.edit(embed=self._build_embed(), view=self)
        except discord.HTTPException:
            pass

    async def _on_select(self, interaction):
        entry_id = int(interaction.data["values"][0])
        entry = next((e for e in self.entries if e["id"] == entry_id), None)
        if entry is None:
            await interaction.response.send_message(
                "That entry isn't here anymore — try /list again.", ephemeral=True
            )
            return
        await EntryDetailView(entry, parent=self).open(interaction)

    async def _on_prev(self, interaction):
        self.page = max(0, self.page - 1)
        self._sync()
        await interaction.response.edit_message(embed=self._build_embed(), view=self)

    async def _on_next(self, interaction):
        self.page = min(self.pages - 1, self.page + 1)
        self._sync()
        await interaction.response.edit_message(embed=self._build_embed(), view=self)

    async def _on_sort(self, interaction):
        self.sort_mode = interaction.data["values"][0]
        self.entries = apply_sort(self.entries, self.sort_mode)
        self.page = 0
        self._sync()
        await interaction.response.edit_message(embed=self._build_embed(), view=self)

    async def _on_jump(self, interaction):
        await interaction.response.send_modal(JumpModal(self))

    async def _on_search(self, interaction):
        await interaction.response.send_modal(SearchModal(self))

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class EntryDetailView(discord.ui.View):
    """The card shown when someone opens an entry from a list. Owners see
    Edit/Delete; everyone else sees upvote/downvote. Always ephemeral, so each
    person interacts with their own copy."""

    def __init__(self, entry, parent):
        super().__init__(timeout=180)
        self.entry = entry
        self.parent = parent  # the ListView to refresh after a change
        self.message = None
        self.is_owner = None  # set in open(), once we know who clicked

    def _embed(self, up, down):
        e = self.entry
        return entry_card_embed(
            title=e["title"], rating=e["rating"], note=e["note"],
            user_id=e["user_id"], up=up, down=down,
            status=e["status"], genres=e["genres"],
        )

    def _build_buttons(self, up, down):
        self.clear_items()
        if self.is_owner:
            edit_btn = discord.ui.Button(emoji="✏️", label="Edit", style=discord.ButtonStyle.primary)
            del_btn = discord.ui.Button(emoji="🗑️", label="Delete", style=discord.ButtonStyle.danger)
            edit_btn.callback = self._on_edit
            del_btn.callback = self._on_delete
            self.add_item(edit_btn)
            self.add_item(del_btn)
        else:
            up_btn = discord.ui.Button(emoji="⬆️", label=str(up), style=discord.ButtonStyle.success)
            down_btn = discord.ui.Button(emoji="⬇️", label=str(down), style=discord.ButtonStyle.danger)
            up_btn.callback = self._make_vote(1)
            down_btn.callback = self._make_vote(-1)
            self.add_item(up_btn)
            self.add_item(down_btn)

    async def open(self, interaction):
        self.is_owner = interaction.user.id == self.entry["user_id"]
        up, down = await db.vote_counts(self.entry["id"])
        self._build_buttons(up, down)
        await interaction.response.send_message(
            embed=self._embed(up, down), view=self, ephemeral=True
        )
        self.message = await interaction.original_response()

    def _make_vote(self, value):
        async def callback(interaction):
            await db.toggle_vote(self.entry["id"], interaction.user.id, value)
            up, down = await db.vote_counts(self.entry["id"])
            self._build_buttons(up, down)
            await interaction.response.edit_message(embed=self._embed(up, down), view=self)
            if self.parent is not None:
                await self.parent.refresh()
        return callback

    async def _on_edit(self, interaction):
        await interaction.response.send_modal(EntryModal(existing=self.entry, parent=self.parent))

    async def _on_delete(self, interaction):
        await db.delete_entry(self.entry["id"])
        embed = discord.Embed(
            title=self.entry["title"],
            description="🗑️ Removed from your list.",
            color=ACCENT,
        )
        self.clear_items()
        await interaction.response.edit_message(embed=embed, view=self)
        if self.parent is not None:
            await self.parent.refresh()


class SearchModal(discord.ui.Modal, title="Search this list"):
    query = discord.ui.TextInput(
        label="Search titles",
        placeholder="type part of a title…",
        max_length=100,
        required=True,
    )

    def __init__(self, source):
        super().__init__()
        self.source = source  # the ListView being searched

    async def on_submit(self, interaction):
        needle = self.query.value.strip().lower()
        base_fetcher = self.source.fetcher

        async def fetcher():
            return [e for e in await base_fetcher() if needle in e["title"].lower()]

        results = await fetcher()
        if not results:
            await interaction.response.send_message(
                f"No entries match “{self.query.value}”.", ephemeral=True
            )
            return
        view = ListView(
            results,
            f"Search: “{self.query.value}”",
            fetcher,
            show_owner=self.source.show_owner,
            sort_mode=self.source.sort_mode,
        )
        await view.start(interaction, ephemeral=True)


class JumpModal(discord.ui.Modal, title="Go to page"):
    page = discord.ui.TextInput(
        label="Page number",
        placeholder="e.g. 3",
        max_length=4,
        required=True,
    )

    def __init__(self, source):
        super().__init__()
        self.source = source  # the ListView to move

    async def on_submit(self, interaction):
        raw = self.page.value.strip()
        if not raw.isdigit():
            await interaction.response.send_message("Enter a page number.", ephemeral=True)
            return
        target = min(max(1, int(raw)), self.source.pages) - 1
        self.source.page = target
        self.source._sync()
        await interaction.response.edit_message(
            embed=self.source._build_embed(), view=self.source
        )


# --- the bot -------------------------------------------------------------

class MangaBot(discord.Client):
    def __init__(self):
        # Default intents only — message_content is NOT requested, so the bot
        # cannot read what people type unless they explicitly invoke a command.
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        await db.init()
        # Re-attach the vote buttons to any past announcement messages so they
        # keep working across restarts (they never time out).
        self.add_dynamic_items(VoteButton)
        if GUILD_ID:
            guild = discord.Object(id=int(GUILD_ID))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()


bot = MangaBot()


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} (id {bot.user.id}). Ready.")


# --- autocomplete --------------------------------------------------------

async def own_title_autocomplete(interaction: discord.Interaction, current: str):
    category = resolve_category(interaction)
    if category is None:
        return []
    titles = await db.get_titles(interaction.guild_id, interaction.user.id, category, current)
    return [app_commands.Choice(name=t, value=t) for t in titles]


# --- commands ------------------------------------------------------------

def _parse_rating(raw):
    """Return (value, error_message). value is None when invalid."""
    raw = raw.strip().replace(",", ".")
    try:
        value = float(raw)
    except ValueError:
        return None, "Rating must be a number, e.g. 9 or 8.5."
    if not 0 <= value <= 10:
        return None, "Rating must be between 0 and 10."
    return value, None


class EntryModal(discord.ui.Modal):
    """The popup form shown by /add (blank) and /edit (pre-filled)."""

    def __init__(self, existing=None, parent=None, category=None):
        super().__init__(title="Edit entry" if existing else "Add to your list")
        self.existing = existing  # the entry dict when editing, else None
        self.parent = parent      # a ListView to refresh after saving, if any
        # editing keeps the entry's own category; adding uses the channel's
        self.category = existing["category"] if existing else category

        self.title_input = discord.ui.TextInput(
            label="Title",
            placeholder="e.g. Tower of God",
            max_length=MAX_TITLE,
            default=existing["title"] if existing else None,
            required=True,
        )
        self.rating_input = discord.ui.TextInput(
            label="Your rating out of 10",
            placeholder="e.g. 9 or 8.5",
            max_length=4,
            default=fmt_rating(existing["rating"]) if existing else None,
            required=True,
        )
        self.note_input = discord.ui.TextInput(
            label="Note (optional)",
            placeholder="a few words about it…",
            style=discord.TextStyle.paragraph,
            max_length=MAX_NOTE,
            default=(existing["note"] if existing else None),
            required=False,
        )
        self.add_item(self.title_input)
        self.add_item(self.rating_input)
        self.add_item(self.note_input)

    async def on_submit(self, interaction: discord.Interaction):
        title = self.title_input.value.strip()
        if not title:
            await interaction.response.send_message("Title can't be empty.", ephemeral=True)
            return
        rating, err = _parse_rating(self.rating_input.value)
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return
        note = self.note_input.value.strip() or None
        owner_name = interaction.user.display_name

        if self.existing:
            renamed = title.lower() != self.existing["title"].lower()
            if renamed and await db.find_entry(
                interaction.guild_id, interaction.user.id, self.category, title
            ):
                await interaction.response.send_message(
                    f"You already have an entry called **{title}**.", ephemeral=True
                )
                return
            await db.update_entry(self.existing["id"], owner_name, title, rating, note)
            entry_id = self.existing["id"]
            up, down = await db.vote_counts(entry_id)
            verb = "✏️ updated an entry"
        else:
            if await db.find_entry(
                interaction.guild_id, interaction.user.id, self.category, title
            ):
                await interaction.response.send_message(
                    f"**{title}** is already in your list — use `/edit` to change it.",
                    ephemeral=True,
                )
                return
            entry_id = await db.add_entry(
                interaction.guild_id, interaction.user.id, owner_name,
                self.category, title, rating, note,
            )
            up, down = 0, 0  # brand-new entry has no votes yet
            verb = "✅ added an entry"

        # Public announcement everyone in the channel can see: who + full card,
        # with ⬆️/⬇️ buttons anyone (except the owner) can vote on any time.
        entry = await db.get_entry(entry_id, interaction.guild_id)
        embed = entry_card_embed(
            title=title, rating=rating, note=note,
            user_id=interaction.user.id, up=up, down=down,
            status=entry["status"], genres=entry["genres"],
        )
        await interaction.response.send_message(
            content=f"**{owner_name}** {verb}:",
            embed=embed,
            view=vote_buttons(entry_id, up, down),
        )
        announcement = await interaction.original_response()
        if self.parent is not None:
            await self.parent.refresh()
        # Private follow-up: pick status + genres. Every change live-updates
        # the announcement card above.
        await TagPickerView(entry, announcement, parent=self.parent).start(interaction)


class TagPickerView(discord.ui.View):
    """Ephemeral follow-up shown right after /add or /edit: pick a status and
    any number of genres (presets + your own custom tags). Every change saves
    immediately and live-updates the public announcement card."""

    def __init__(self, entry, announcement, parent=None):
        super().__init__(timeout=300)
        self.entry = entry
        self.announcement = announcement  # the public card to keep in sync
        self.parent = parent              # a ListView to refresh, if any
        self.message = None
        self._sync()

    def _genre_options(self):
        """Presets plus this entry's custom tags, capped at Discord's 25."""
        customs = [g for g in self.entry["genres"] if g not in PRESET_GENRES]
        return (PRESET_GENRES + customs)[:MAX_GENRE_OPTIONS]

    def _sync(self):
        self.clear_items()

        status_select = discord.ui.Select(placeholder="Status…", min_values=1, max_values=1)
        for key, label in STATUS_LABELS.items():
            status_select.add_option(
                label=label, value=key, default=(key == self.entry["status"])
            )
        status_select.callback = self._on_status
        self.add_item(status_select)

        options = self._genre_options()
        genre_select = discord.ui.Select(
            placeholder="Genres (pick any that fit)…",
            min_values=0,
            max_values=len(options),
        )
        for g in options:
            genre_select.add_option(label=g[:100], default=(g in self.entry["genres"]))
        genre_select.callback = self._on_genres
        self.add_item(genre_select)

        custom_btn = discord.ui.Button(
            emoji="➕", label="Custom genre", style=discord.ButtonStyle.secondary
        )
        done_btn = discord.ui.Button(emoji="✔️", label="Done", style=discord.ButtonStyle.success)
        custom_btn.callback = self._on_custom
        done_btn.callback = self._on_done
        self.add_item(custom_btn)
        self.add_item(done_btn)

    def _summary_embed(self):
        e = self.entry
        return discord.Embed(
            title=f"🏷️ Tags for “{e['title']}”",
            description=(
                f"**Status:** {STATUS_LABELS.get(e['status'], e['status'])}\n"
                f"**Genres:** {fmt_genres(e['genres']) if e['genres'] else '*none yet*'}\n\n"
                "Changes save instantly — hit **Done** when you're happy."
            ),
            color=ACCENT,
        )

    async def start(self, interaction):
        self.message = await interaction.followup.send(
            embed=self._summary_embed(), view=self, ephemeral=True, wait=True
        )

    async def _after_change(self, interaction):
        """Save already happened — re-render the picker, the public card, and
        any open list."""
        self._sync()
        await interaction.response.edit_message(embed=self._summary_embed(), view=self)
        await self._sync_announcement()
        if self.parent is not None:
            await self.parent.refresh()

    async def _sync_announcement(self):
        if self.announcement is None:
            return
        try:
            e = self.entry
            up, down = await db.vote_counts(e["id"])
            embed = entry_card_embed(
                title=e["title"], rating=e["rating"], note=e["note"],
                user_id=e["user_id"], up=up, down=down,
                status=e["status"], genres=e["genres"],
            )
            await self.announcement.edit(embed=embed)
        except discord.HTTPException:
            pass

    async def _on_status(self, interaction):
        self.entry["status"] = interaction.data["values"][0]
        await db.set_status(self.entry["id"], self.entry["status"])
        await self._after_change(interaction)

    async def _on_genres(self, interaction):
        picked = set(interaction.data["values"])
        # keep the dropdown's display order in the stored list
        self.entry["genres"] = [g for g in self._genre_options() if g in picked]
        await db.set_genres(self.entry["id"], self.entry["genres"])
        await self._after_change(interaction)

    async def _on_custom(self, interaction):
        await interaction.response.send_modal(CustomGenreModal(self))

    async def _on_done(self, interaction):
        self.clear_items()
        await interaction.response.edit_message(embed=self._summary_embed(), view=self)
        self.stop()

    async def on_timeout(self):
        for child in self.children:
            child.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


class CustomGenreModal(discord.ui.Modal, title="Add custom genre(s)"):
    genres_input = discord.ui.TextInput(
        label="Genre tag(s), comma separated",
        placeholder="e.g. Cultivation, Villainess, Cooking",
        max_length=100,
        required=True,
    )

    def __init__(self, picker):
        super().__init__()
        self.picker = picker

    async def on_submit(self, interaction):
        entry = self.picker.entry
        have = {g.lower() for g in entry["genres"]}
        preset_by_lower = {g.lower(): g for g in PRESET_GENRES}
        added, full = [], False
        for raw in self.genres_input.value.split(","):
            tag = " ".join(raw.split())[:50]
            if not tag or tag.lower() in have:
                continue
            # typing a preset's name just selects the preset (same casing)
            tag = preset_by_lower.get(tag.lower(), tag)
            if tag not in PRESET_GENRES and len(self.picker._genre_options()) >= MAX_GENRE_OPTIONS:
                full = True
                break
            entry["genres"].append(tag)
            have.add(tag.lower())
            added.append(tag)
        if not added:
            msg = (
                "The genre dropdown is full — remove a tag first."
                if full else "Nothing new to add — those tags are already on this entry."
            )
            await interaction.response.send_message(msg, ephemeral=True)
            return
        await db.set_genres(entry["id"], entry["genres"])
        await self.picker._after_change(interaction)


@bot.tree.command(name="add", description="Add a title to your list (opens a form)")
@app_commands.guild_only()
async def add_cmd(interaction: discord.Interaction):
    category = resolve_category(interaction)
    if category is None:
        await interaction.response.send_message(wrong_channel_message(), ephemeral=True)
        return
    await interaction.response.send_modal(EntryModal(category=category))


@bot.tree.command(name="edit", description="Edit one of your entries (opens a form)")
@app_commands.guild_only()
@app_commands.autocomplete(title=own_title_autocomplete)
@app_commands.describe(title="Which of your titles to edit")
async def edit_cmd(interaction: discord.Interaction, title: str):
    category = resolve_category(interaction)
    if category is None:
        await interaction.response.send_message(wrong_channel_message(), ephemeral=True)
        return
    entry = await db.find_entry(interaction.guild_id, interaction.user.id, category, title)
    if not entry:
        await interaction.response.send_message(
            "That title isn't in this channel's list.", ephemeral=True
        )
        return
    await interaction.response.send_modal(EntryModal(existing=entry))


@bot.tree.command(name="remove", description="Delete one of your entries")
@app_commands.guild_only()
@app_commands.autocomplete(title=own_title_autocomplete)
@app_commands.describe(title="Which of your titles to remove")
async def remove_cmd(interaction: discord.Interaction, title: str):
    category = resolve_category(interaction)
    if category is None:
        await interaction.response.send_message(wrong_channel_message(), ephemeral=True)
        return
    entry = await db.find_entry(interaction.guild_id, interaction.user.id, category, title)
    if not entry:
        await interaction.response.send_message(
            "That title isn't in this channel's list.", ephemeral=True
        )
        return
    await db.delete_entry(entry["id"])
    await interaction.response.send_message(
        f"🗑️ Removed **{entry['title']}** from your list.", ephemeral=True
    )


@bot.tree.command(
    name="list",
    description="Browse a user's list, or the whole server's list if no user is given",
)
@app_commands.guild_only()
@app_commands.describe(user="Whose list to show (leave empty for the whole server)")
async def list_cmd(interaction: discord.Interaction, user: discord.Member = None):
    gid = interaction.guild_id
    category = resolve_category(interaction)
    if category is None:
        await interaction.response.send_message(wrong_channel_message(), ephemeral=True)
        return
    await db.refresh_owner_name(gid, interaction.user.id, interaction.user.display_name)
    cat_label = CATEGORY_LABELS.get(category, "List")
    if user is not None:
        async def fetcher():
            return await db.get_user_entries(gid, user.id, category)
        label = f"{user.display_name}'s list · {cat_label}"
        show_owner = False  # everything on this page has the same owner
        sort_mode = "rating"  # a personal list reads best by the owner's rating
        empty_msg = f"{user.mention} hasn't added anything in this list yet."
    else:
        async def fetcher():
            return await db.get_server_entries(gid, category)
        label = f"Server list · {cat_label}"
        show_owner = True
        sort_mode = "votes"  # the server list leads with the most-upvoted picks
        empty_msg = "This list is empty — add something with `/add`!"

    entries = await fetcher()
    if not entries:
        await interaction.response.send_message(empty_msg, ephemeral=True)
        return

    view = ListView(entries, label, fetcher, show_owner=show_owner, sort_mode=sort_mode)
    await view.start(interaction)


async def vote_autocomplete(interaction: discord.Interaction, current: str):
    category = resolve_category(interaction)
    if category is None:
        return []
    # Keep the searcher's own entries labelled with their current name.
    await db.refresh_owner_name(
        interaction.guild_id, interaction.user.id, interaction.user.display_name
    )
    rows = await db.search_entries(interaction.guild_id, category, current.strip())
    choices = []
    for e in rows:
        who = e["owner_name"] or "someone"
        name = f"{e['title']} — {who} (⭐{fmt_rating(e['rating'])})"
        choices.append(app_commands.Choice(name=name[:100], value=str(e["id"])))
    return choices


@bot.tree.command(
    name="vote", description="Find any entry by title and upvote/downvote it"
)
@app_commands.guild_only()
@app_commands.autocomplete(entry=vote_autocomplete)
@app_commands.describe(entry="Start typing a title, then pick it from the list")
async def vote_cmd(interaction: discord.Interaction, entry: str):
    category = resolve_category(interaction)
    if category is None:
        await interaction.response.send_message(wrong_channel_message(), ephemeral=True)
        return
    # `entry` is the entry id when picked from autocomplete. If the user typed
    # free text and hit enter, try to resolve it to a single match.
    if entry.isdigit():
        target = await db.get_entry(int(entry), interaction.guild_id)
    else:
        matches = await db.search_entries(interaction.guild_id, category, entry.strip())
        if len(matches) == 1:
            target = await db.get_entry(matches[0]["id"], interaction.guild_id)
        else:
            await interaction.response.send_message(
                "Pick an entry from the suggestions as you type.", ephemeral=True
            )
            return

    if not target:
        await interaction.response.send_message(
            "Couldn't find that entry — try again.", ephemeral=True
        )
        return
    await EntryDetailView(target, parent=None).open(interaction)


@bot.tree.command(name="help", description="How to use the list tracker")
@app_commands.guild_only()
async def help_cmd(interaction: discord.Interaction):
    embed = discord.Embed(
        title="📚 weeblist — commands",
        color=ACCENT,
        description=(
            "**/add** — opens a form to add a title (name, ⭐ rating /10, optional note), "
            "then a tag picker for **status** (📖 running / ✅ completed / ⏸️ hiatus / "
            "🚮 dropped / ❌ cancelled) and **genres** — pick as many as you like, or add "
            "your own with ➕ **Custom genre**\n"
            "**/edit** `title` — opens the form pre-filled to change one of yours "
            "(tags included)\n"
            "**/remove** `title` — delete one of your entries\n"
            "**/list** *(user)* — browse someone's list; leave **user** empty for "
            "the consolidated server list\n"
            "**/vote** `entry` — type any title, pick it, and ⬆️ ⬇️ vote — best when "
            "the list is long\n\n"
            "Each channel has its **own separate list** (e.g. manga in one channel, "
            "shows/movies in another) — commands act on the list for the channel "
            "you run them in.\n\n"
            "**In a list:** ◀ ▶ page through (or click the **Page x/y** button to jump), "
            "**Sort by…** to reorder (votes / rating / recently updated / A→Z), "
            "🔍 **Search** to filter by title, and pick an entry from the top dropdown to "
            "open it. If it's **someone else's** you can ⬆️ ⬇️ vote on it; if it's "
            "**yours** you get ✏️ Edit / 🗑️ Delete.\n"
            "You set your own ⭐ rating; everyone else votes."
        ),
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit(
            "DISCORD_TOKEN is not set. Copy .env.example to .env and paste your bot token."
        )
    bot.run(TOKEN)

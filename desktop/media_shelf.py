#!/usr/bin/python3
"""Media Shelf for the Linux desktop: the TV app's movies and shows in a window, played in an installed player."""
import collections
import json
import os
import sys
import threading
import time

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gsk, Gtk, Pango  # noqa: E402

import catalog  # noqa: E402
import players  # noqa: E402
from catalog import nas  # noqa: E402

APP_ID = "local.mediashelf.Shelf"
HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(GLib.get_user_config_dir(), "media-shelf", "settings.json")
DOT = "   ·   "
CREDIT = 'Titles, synopses, ratings and posters come from <a href="https://www.themoviedb.org">TMDB</a>.'
NOTICE = "This application uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB."


def read_settings():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            found = json.load(f)
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def write_settings(settings):
    try:
        os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
        with open(SETTINGS + ".new", "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=1)
        os.replace(SETTINGS + ".new", SETTINGS)
    except OSError as e:
        print(f"media-shelf: settings not saved: {e}", file=sys.stderr)


def later(call, *args):
    """Runs call on the main thread; for worker threads."""
    def once():
        call(*args)
        return GLib.SOURCE_REMOVE
    GLib.idle_add(once, priority=GLib.PRIORITY_DEFAULT)


def in_background(call, *args):
    threading.Thread(target=call, args=args, daemon=True).start()


class Artwork:
    """Reads saved pictures off the share on a few threads (each is ~25 ms of round trips). GTK prepares some 30
    rows beyond the screen, so the pictures nearest the middle of the view go first, whenever they were asked for."""
    LIMIT = 160 << 20  # bytes of decoded pictures kept; a poster is about half a megabyte

    def __init__(self, threads=6):
        self.memory, self.used = collections.OrderedDict(), 0
        self.waiting, self.arrived = [], threading.Condition()
        self.middle = 0  # position of the title in the middle of the view
        for _ in range(threads):
            in_background(self.work)

    def get(self, path, show, position=None):
        """Calls show(texture) at once if the picture is in memory, else when it has been read. Returns a
        request to drop() when the picture is no longer wanted. No position means ahead of all the titles."""
        path = (self.stamp, path)
        if path in self.memory:
            self.memory.move_to_end(path)
            show(self.memory[path])
            return None
        request = [path, show, position]
        with self.arrived:
            self.waiting.append(request)
            self.arrived.notify()
        return request

    @staticmethod
    def drop(request):
        if request:
            request[1] = None

    def forget(self):
        self.memory.clear()
        self.used = 0

    def work(self):
        while True:
            with self.arrived:
                while not self.waiting:
                    self.arrived.wait()
                self.waiting = [r for r in self.waiting if r[1]]
                if not self.waiting:
                    continue
                request = min(self.waiting, key=lambda r: -1 if r[2] is None else abs(r[2] - self.middle))
                self.waiting.remove(request)
            try:
                stamp, path = request[0]
                texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(catalog.picture(path, stamp)))
            except (OSError, GLib.Error) as e:
                print(f"media-shelf: no picture from {request[0]}: {e}", file=sys.stderr)
                continue
            later(self.done, request, texture)

    def done(self, request, texture):
        path, show, _ = request
        if path not in self.memory:
            self.memory[path] = texture
            self.used += self.weigh(texture)
            while self.used > self.LIMIT and len(self.memory) > 1:
                self.used -= self.weigh(self.memory.popitem(last=False)[1])
        if show:
            show(texture)

    @staticmethod
    def weigh(texture):
        return texture.get_width() * texture.get_height() * 4


class Art(Gtk.Widget):
    """A picture at a fixed size, scaled to fill it. A Gtk.Picture would ask for its file's own size, and the
    grid would then make its columns that wide."""
    __gtype_name__ = "ShelfArt"

    def __init__(self, width, height):
        super().__init__(overflow=Gtk.Overflow.HIDDEN, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                         css_classes=["art"], accessible_role=Gtk.AccessibleRole.PRESENTATION)
        self.width, self.height, self.texture = width, height, None

    def show(self, texture):
        self.texture = texture
        self.queue_draw()

    def do_measure(self, orientation, for_size):
        n = self.width if orientation == Gtk.Orientation.HORIZONTAL else self.height
        return n, n, -1, -1

    def do_snapshot(self, snapshot):
        if not self.texture:
            return
        width, height = self.get_width(), self.get_height()
        scale = max(width / self.texture.get_width(), height / self.texture.get_height())
        w, h = self.texture.get_width() * scale, self.texture.get_height() * scale
        snapshot.append_scaled_texture(self.texture, Gsk.ScalingFilter.TRILINEAR,
                                       Graphene.Rect().init((width - w) / 2, (height - h) / 2, w, h))


class Entry(GObject.Object):
    """A catalog.Item as a list model wants it."""
    __gtype_name__ = "ShelfEntry"

    def __init__(self, item):
        super().__init__()
        self.item = item


def label(css, lines=1, **properties):
    """A label that never asks for more width than it's given."""
    return Gtk.Label(css_classes=css, xalign=0, width_chars=1, max_width_chars=1, hexpand=True, lines=lines,
                     wrap=lines > 1, wrap_mode=Pango.WrapMode.WORD_CHAR, ellipsize=Pango.EllipsizeMode.END, **properties)


class Cell(Gtk.Box):
    """One title: a poster with its name below in the grid, or a preview with its name beside it in a list."""
    __gtype_name__ = "ShelfCell"

    def __init__(self, artwork, poster):
        super().__init__(orientation=Gtk.Orientation.VERTICAL if poster else Gtk.Orientation.HORIZONTAL,
                         spacing=8 if poster else 16, halign=Gtk.Align.CENTER if poster else Gtk.Align.FILL)
        self.artwork, self.poster, self.request = artwork, poster, None
        self.art = Art(168, 252) if poster else Art(160, 90)
        self.icon = Gtk.Image(pixel_size=40, css_classes=["dim"])
        picture = Gtk.Overlay(child=self.art, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        picture.add_overlay(self.icon)
        self.title, self.detail = label(["title"], 2), label(["detail"])
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                       valign=Gtk.Align.START if poster else Gtk.Align.CENTER)
        text.append(self.title)
        text.append(self.detail)
        self.append(picture)
        self.append(text)

    def show(self, item, position):
        self.clear()
        self.title.set_text(item.title)
        facts = [item.rating, item.length()]
        facts += item.tags if self.poster else [item.size_text, item.date]  # tags tell copies of a film apart
        self.detail.set_text((" · " if self.poster else DOT).join(f for f in facts if f))
        self.set_tooltip_text(item.name)
        self.icon.set_from_icon_name("folder-symbolic" if item.is_folder else "video-x-generic-symbolic")
        saved = (self.poster and item.poster) or item.preview
        if saved:
            self.request = self.artwork.get(saved, self.draw, position)

    def draw(self, texture):
        self.icon.set_visible(False)
        self.art.show(texture)

    def clear(self):
        self.artwork.drop(self.request)
        self.request = None
        self.icon.set_visible(True)
        self.art.show(None)


class Detail(Gtk.Box):
    """The pane beside the titles: the highlighted one's picture, facts, synopsis and buttons."""
    __gtype_name__ = "ShelfDetail"

    def __init__(self, artwork):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=["detail-pane"], hexpand=False)
        self.set_size_request(400, -1)
        self.artwork, self.request = artwork, None
        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True, css_classes=["detail-art"])
        self.title = Gtk.Label(css_classes=["detail-title"], xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True)
        self.facts = Gtk.Label(css_classes=["facts"], xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.overview = Gtk.Label(css_classes=["overview"], xalign=0, yalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True)
        self.play = Adw.SplitButton(css_classes=["suggested-action"], action_name="win.activate", dropdown_tooltip="Choose the player",
                                    child=Adw.ButtonContent(icon_name="media-playback-start-symbolic", label="Play"))
        self.open = Gtk.Button(label="Open", action_name="win.open")
        buttons = Gtk.Box(spacing=8, css_classes=["buttons"])
        buttons.append(self.play)
        buttons.append(self.open)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for part in (self.picture, self.title, self.facts, buttons, self.overview):
            page.append(part)
        self.scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True, child=page)
        self.append(self.scroller)

    def show(self, item):
        self.artwork.drop(self.request)
        self.request = None
        self.picture.set_paintable(None)
        self.scroller.set_visible(item is not None)
        if not item:
            return
        self.scroller.get_vadjustment().set_value(0)
        self.picture.set_size_request(-1, 400 if item.poster else 140)
        self.picture.set_visible(bool(item.poster or item.preview))
        if saved := item.poster or item.preview:
            self.request = self.artwork.get(saved, self.picture.set_paintable)
        self.title.set_text(item.title)
        text = item.overview or ("" if item.name == item.title else item.name)
        self.overview.set_text(text)
        self.overview.set_visible(bool(text))

    def describe(self, item, size):
        lines = [item.rating, item.length(True), ", ".join(item.genres)], [*item.tags, size, item.date]
        self.facts.set_text("\n".join(DOT.join(p for p in line if p) for line in lines if any(line)))

    def buttons(self, plays, opens, menu=None, player=""):
        self.play.set_visible(plays)
        self.play.set_menu_model(menu)
        self.play.set_tooltip_text(f"Play in {player}" if player else None)
        self.open.set_visible(opens)
        self.open.set_label("Open folder" if plays else "Open")
        self.open.set_css_classes([] if plays else ["suggested-action"])


class Window(Adw.ApplicationWindow):
    __gtype_name__ = "ShelfWindow"

    def __init__(self, app, settings):
        super().__init__(application=app, title="Media Shelf", width_request=780, height_request=480)
        self.settings = settings
        self.path = settings.get("path") if catalog.valid(settings.get("path")) else "movies"
        order = settings.get("sort")
        self.order = order if isinstance(order, int) and 0 <= order < len(catalog.ORDERS) else 0
        size = settings.get("size")
        self.set_default_size(*(size if isinstance(size, list) and len(size) == 2 and all(isinstance(n, int) and n > 0 for n in size) else (1440, 900)))
        if settings.get("maximized"):
            self.maximize()
        self.items, self.query, self.ticket = [], "", 0
        self.positions = {}  # the title last highlighted in each folder, so Back returns to it
        self.genres = {}     # each folder's genre filter, for this session
        self.films = {}      # movie folder -> its only video, or None
        self.menus = {}      # content type -> menu of players
        self.syncing = False
        self.looking = 0     # timer for looking inside the highlighted movie's folder
        self.artwork = Artwork()
        self.build()
        self.actions()
        self.connect("close-request", self.closing)
        self.load()
        in_background(self.check_snapshot)

    def check_snapshot(self):
        if catalog.synchronize():
            later(self.snapshot_changed)

    def snapshot_changed(self):
        self.remember()
        self.films.clear()
        self.load()

    # Layout

    def build(self):
        self.back = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Back (Backspace)", action_name="win.back")
        self.tabs = {}
        tabs = Gtk.Box(spacing=6)
        for library, name in catalog.LIBRARIES.items():
            tab = self.tabs[library] = Gtk.ToggleButton(label=name, css_classes=["tab"])
            tab.connect("clicked", lambda _, to=library: self.go(to))
            tabs.append(tab)
        self.search = Gtk.SearchEntry(hexpand=True, search_delay=80)
        self.search.connect("search-changed", self.searched)
        self.search.connect("activate", lambda _: self.focus_titles())
        self.search.connect("stop-search", lambda _: (self.search.set_text(""), self.focus_titles()))
        down = Gtk.EventControllerKey()
        down.connect("key-pressed", lambda _c, key, *_: key == Gdk.KEY_Down and self.focus_titles())
        self.search.add_controller(down)
        self.genre = Gtk.DropDown(visible=False, tooltip_text="Show one genre")
        self.genre.connect("notify::selected", self.genre_chosen)
        self.sort = Gtk.DropDown.new_from_strings(catalog.ORDERS)
        self.sort.set_tooltip_text("Sort this folder")
        self.sort.set_selected(self.order)
        self.sort.connect("notify::selected", self.sort_chosen)
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh (F5)", action_name="win.refresh")
        about = Gtk.Button(icon_name="help-about-symbolic", tooltip_text="About Media Shelf", action_name="win.about")
        header = Adw.HeaderBar(title_widget=Adw.Clamp(maximum_size=460, child=self.search, hexpand=True))
        header.pack_start(self.back)
        header.pack_start(tabs)
        for control in (about, refresh, self.sort, self.genre):
            header.pack_end(control)

        self.crumbs = Gtk.Box(hexpand=True)
        self.status = Gtk.Label(css_classes=["dim"])
        info = Gtk.Box(css_classes=["info"], spacing=12)
        info.append(self.crumbs)
        info.append(self.status)

        self.store = Gio.ListStore(item_type=Entry)
        self.selection = Gtk.SingleSelection(model=self.store)
        self.selection.connect("notify::selected-item", self.highlighted)
        self.grid = Gtk.GridView(factory=self.factory(True), min_columns=2, max_columns=24, css_classes=["titles"])
        self.list = Gtk.ListView(factory=self.factory(False), css_classes=["titles"])
        self.pages = Gtk.Stack(vexpand=True)
        for name, view in (("grid", self.grid), ("list", self.list)):
            view.connect("activate", lambda _v, _n: self.activate_title())
            scroller = Gtk.ScrolledWindow(child=view, hscrollbar_policy=Gtk.PolicyType.NEVER)
            for change in ("value-changed", "changed"):
                scroller.get_vadjustment().connect(change, self.scrolled)
            self.pages.add_named(scroller, name)
        self.message = Adw.StatusPage()
        self.retry = Gtk.Button(label="Try again", halign=Gtk.Align.CENTER, css_classes=["suggested-action", "pill"], action_name="win.refresh")
        self.message.set_child(self.retry)
        self.pages.add_named(self.message, "message")
        wait = Gtk.Spinner(spinning=True, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        wait.set_size_request(40, 40)
        self.pages.add_named(wait, "wait")

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        left.append(info)
        left.append(self.pages)
        self.detail = Detail(self.artwork)
        body = Gtk.Box()
        body.append(left)
        body.append(self.detail)
        view = Adw.ToolbarView(content=body)
        view.add_top_bar(header)
        self.toasts = Adw.ToastOverlay(child=view)
        self.set_content(self.toasts)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 1080px"))
        narrow.add_setter(self.detail, "visible", False)
        self.add_breakpoint(narrow)

    def factory(self, poster):
        factory = Gtk.SignalListItemFactory()

        def setup(_, slot):
            cell = Cell(self.artwork, poster)
            click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
            click.connect("pressed", lambda _g, _n, x, y: self.context_menu(slot.get_position(), cell, x, y))
            cell.add_controller(click)
            slot.set_child(cell)

        factory.connect("setup", setup)
        factory.connect("bind", lambda _, slot: slot.get_child().show(slot.get_item().item, slot.get_position()))
        factory.connect("unbind", lambda _, slot: slot.get_child().clear())
        return factory

    def actions(self):
        def add(name, call, kind=None, state=None):
            action = Gio.SimpleAction(name=name, parameter_type=kind and GLib.VariantType(kind), state=state)
            action.connect("activate", lambda a, value: call(value.unpack()) if value else call())
            self.add_action(action)
            return action

        self.back_action = add("back", self.go_back)
        add("refresh", self.refresh)
        add("about", self.about)
        add("search", self.search.grab_focus)
        add("library", self.go, "s")
        add("activate", self.activate_title)
        add("open", lambda: self.open(self.current))
        add("play-with", self.play_with, "s")
        self.player_action = add("player", self.choose_player, "s", GLib.Variant("s", self.settings.get("player") or ""))
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.key_pressed)
        self.add_controller(keys)
        mouse = Gtk.GestureClick(button=8, propagation_phase=Gtk.PropagationPhase.CAPTURE)
        mouse.connect("pressed", lambda *_: self.go_back())
        self.add_controller(mouse)

    def key_pressed(self, _controller, key, _code, state):
        """Keys nothing else used: Backspace and Escape go back, and typing starts a search."""
        focus = self.get_focus()
        if focus and (focus.is_ancestor(self.search) or focus.get_ancestor(Gtk.Popover) or focus.get_ancestor(Adw.Dialog)):
            return False
        if key in (Gdk.KEY_BackSpace, Gdk.KEY_Escape):
            if key == Gdk.KEY_Escape and self.search.get_text():
                self.search.set_text("")
            else:
                self.go_back()
            return True
        letter = chr(Gdk.keyval_to_unicode(key))
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SUPER_MASK) or not letter.isprintable() or letter.isspace():
            return False
        self.search.grab_focus()
        self.search.set_text(self.search.get_text() + letter)
        self.search.set_position(-1)
        return True

    # Folders

    @property
    def view(self):
        return self.list if "/" in self.path else self.grid

    @property
    def current(self):
        entry = self.selection.get_selected_item()
        return entry.item if entry else None

    def focus_titles(self):
        if len(self.store):
            self.view.grab_focus()
        return True

    def remember(self):
        if self.current and catalog.parent(self.current.path) == self.path:
            self.positions[self.path] = self.current.name

    def go(self, path):
        self.remember()
        self.path = path
        self.query = ""
        self.search.set_text("")
        self.save(path=path)
        self.load()

    def go_back(self):
        up = catalog.parent(self.path)
        if up:
            self.positions[up] = self.path.rpartition("/")[2]
            self.go(up)

    def open(self, item):
        if item and item.is_folder:
            self.go(item.path)

    def refresh(self):
        self.remember()
        self.artwork.forget()
        self.films.clear()
        self.load(refresh=True)

    def load(self, mounted=False, refresh=False):
        """Reads the folder on a thread. The old titles stay up until the new ones arrive, or a spinner after
        a moment. The ticket makes the last folder asked for win."""
        self.ticket += 1
        self.show_place()
        GLib.timeout_add(300, self.still_loading, self.ticket)
        in_background(self.read, self.ticket, self.path, mounted, refresh)

    def read(self, ticket, path, mounted, refresh):
        try:
            # Just connected: the mounted folder can turn up a moment after GNOME says it is done.
            for _ in range(30 if mounted else 0):
                if os.path.isdir(catalog.share()):
                    break
                time.sleep(0.1)
            found = catalog.snapshot(path, refresh or mounted)
        except Exception as e:  # whatever it is, show it rather than spin forever
            found = e
        later(self.loaded, ticket, path, found, mounted)

    def still_loading(self, ticket):
        if ticket == self.ticket and ticket != getattr(self, "finished", 0):
            self.pages.set_visible_child_name("wait")
            self.detail.show(None)
        return GLib.SOURCE_REMOVE

    def loaded(self, ticket, path, found, mounted):
        if ticket != self.ticket:
            return
        if isinstance(found, catalog.NotMounted) and not mounted and "SHARE" not in os.environ:
            return self.mount()
        self.finished = ticket
        if isinstance(found, Exception):
            gone = isinstance(found, GLib.Error) and found.matches(Gio.io_error_quark(), Gio.IOErrorEnum.NOT_FOUND)
            if gone and catalog.parent(path):
                self.toasts.add_toast(Adw.Toast(title=f"{GLib.markup_escape_text(path.rpartition('/')[2])} is no longer there"))
                return self.go_back()
            return self.problem(found)
        self.items, self.artwork.stamp = found
        self.fill_genres()
        self.render(self.positions.get(path), focus=True)

    def mount(self):
        """Asks GNOME to connect to the share; it puts up its own login window if it needs one."""
        ticket = self.ticket

        def done(share, result):
            if ticket != self.ticket:
                return
            try:
                share.mount_enclosing_volume_finish(result)
            except GLib.Error as e:
                if not e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.ALREADY_MOUNTED):
                    self.finished = ticket
                    return self.problem(e)
            self.load(mounted=True)

        Gio.File.new_for_uri(nas.uri()).mount_enclosing_volume(
            Gio.MountMountFlags.NONE, Gtk.MountOperation(parent=self), None, done)

    def problem(self, error):
        self.items = []
        self.render()
        if isinstance(error, catalog.NotSet):
            self.say("network-server-symbolic", "No NAS is set yet", f"In {nas.HERE}, copy share.conf.example to share.conf and put yours in it.", retry=True)
        else:
            why = f"{catalog.share()} isn’t there." if isinstance(error, catalog.NotMounted) else getattr(error, "message", str(error))
            self.say("network-offline-symbolic", f"Couldn’t open {nas.settings()['host'] or 'the share'}", why, retry=True)
        self.status.set_text("")

    def say(self, icon, title, text="", retry=False):
        self.message.set_icon_name(icon)
        self.message.set_title(GLib.markup_escape_text(title))
        self.message.set_description(GLib.markup_escape_text(text))
        self.retry.set_visible(retry)
        self.pages.set_visible_child_name("message")

    def show_place(self):
        """Back button, tabs and the trail of folders."""
        parts = self.path.split("/")
        self.back_action.set_enabled(len(parts) > 1)
        for library, tab in self.tabs.items():
            tab.set_active(library == parts[0])
        self.search.set_placeholder_text("Search this folder" if len(parts) > 1 else f"Search {catalog.LIBRARIES[parts[0]]}")
        while child := self.crumbs.get_first_child():
            self.crumbs.remove(child)
        for depth, part in enumerate(parts if len(parts) > 1 else [], 1):
            here = depth == len(parts)
            name = catalog.LIBRARIES[part] if depth == 1 else part
            if depth > 1:
                self.crumbs.append(Gtk.Label(label="›", css_classes=["dim"]))
            if here:
                self.crumbs.append(Gtk.Label(label=name, css_classes=["here"], ellipsize=Pango.EllipsizeMode.END))
            else:
                crumb = Gtk.Button(label=name, css_classes=["flat", "crumb"])
                crumb.connect("clicked", lambda _, to="/".join(parts[:depth]), came="/".join(parts[:depth + 1]): self.climb(to, came))
                self.crumbs.append(crumb)

    def climb(self, to, came):
        self.positions[to] = came.rpartition("/")[2]
        self.go(to)

    # Titles

    def render(self, highlight=None, focus=False):
        """Fills the view with the items that pass the search and genre, highlighting one by name or the first."""
        shown = catalog.arrange(self.items, self.query, self.genres.get(self.path), self.order)
        view, other = (self.list, self.grid) if "/" in self.path else (self.grid, self.list)
        at = next((n for n, i in enumerate(shown) if i.name == highlight), 0)
        self.syncing = True
        other.set_model(None)
        self.store.splice(0, len(self.store), [Entry(i) for i in shown])
        if view.get_model() is None:
            view.set_model(self.selection)
        if shown:
            self.selection.set_selected(at)
        self.syncing = False
        self.highlighted()
        self.status.set_text(f"{len(shown)} item" + ("" if len(shown) == 1 else "s"))
        if shown:
            self.pages.set_visible_child_name("list" if view is self.list else "grid")
            self.reveal(view, at, focus)
        elif self.items:
            self.say("edit-find-symbolic", "No matches in this folder")
        else:
            self.say("folder-symbolic", "No videos or folders here")

    def reveal(self, view, at, focus):
        """Scrolls to a title, and gives it the keyboard. A view just filled can't take the focus until it has
        been laid out, so this tries again each frame for a moment."""
        self.revealing = turn = object()
        tries = iter(range(30))

        def frame(*_):
            if self.revealing is not turn or at >= len(self.store):
                return GLib.SOURCE_REMOVE
            view.scroll_to(at, Gtk.ListScrollFlags.FOCUS if focus else Gtk.ListScrollFlags.NONE, None)
            return focus and not view.grab_focus() and next(tries, None) is not None
        view.add_tick_callback(frame)

    def scrolled(self, place):
        if place.get_upper() > 0:
            self.artwork.middle = int((place.get_value() + place.get_page_size() / 2) / place.get_upper() * len(self.store))

    def searched(self, entry):
        if entry.get_text() != self.query:
            self.query = entry.get_text()
            # Clearing the search stays on the title it found.
            self.render(self.current.name if self.current and not self.query.strip() else None)

    def sort_chosen(self, *_):
        self.order = self.sort.get_selected()
        self.save(sort=self.order)
        self.render(focus=True)

    def fill_genres(self):
        """Genres come from TMDB, so only top-level titles have them; the filter shows where any entry does."""
        counts = catalog.genre_counts(self.items)
        names = [name for name, _ in counts]
        wanted = self.genres.get(self.path)
        if wanted not in names:
            self.genres.pop(self.path, None)
        self.syncing = True
        self.genre_names = [None, *names]
        self.genre.set_model(Gtk.StringList.new([f"All genres ({len(self.items)})", *(f"{g} ({n})" for g, n in counts)]))
        self.genre.set_selected(names.index(wanted) + 1 if wanted in names else 0)
        self.genre.set_visible(bool(names))
        self.syncing = False

    def genre_chosen(self, *_):
        if self.syncing:
            return
        self.genres[self.path] = self.genre_names[self.genre.get_selected()]
        self.render(focus=True)

    def highlighted(self, *_):
        if self.syncing:
            return
        item = self.current
        self.detail.show(item)
        if self.looking:
            GLib.source_remove(self.looking)
            self.looking = 0
        if not item:
            return
        self.offer(item, self.films.get(item.path, item))
        if self.may_be_film(item) and item.path not in self.films:
            # Wait until the highlight rests, so holding an arrow key doesn't read every folder it passes.
            self.looking = GLib.timeout_add(120, self.look, item)

    def look(self, item):
        self.looking = 0
        self.film(item, lambda video: self.current is item and self.offer(item, video))
        return GLib.SOURCE_REMOVE

    def offer(self, item, video):
        """Sets the pane's buttons and size. video: what Play would play, None if nothing. For a movie folder not
        looked into yet it's the folder itself: nearly all hold one film, so Play shows at once."""
        if item.is_folder and not self.may_be_film(item):
            video = None
        self.detail.describe(item, "Folder" if not video else "" if video.is_folder else video.size_text)
        player = video and self.player_for(video.name)
        self.detail.buttons(video is not None, item.is_folder, video and self.player_menu(video.name), player.get_name() if player else "")

    # Playing

    @staticmethod
    def may_be_film(item):
        return item.is_folder and catalog.parent(item.path) == "movies"

    def film(self, item, then):
        """Calls then(video) with the only video in a movie's folder, or None; read once on a thread."""
        if item.path in self.films:
            return then(self.films[item.path])

        def found(video):
            self.films[item.path] = video
            then(video)

        def look():
            try:
                video = catalog.only_video(item)
            except GLib.Error:
                video = None
            later(found, video)
        in_background(look)

    def with_video(self, item, then):
        """then(video) with what playing this item means, or None for a folder to open instead."""
        if item.is_folder and not self.may_be_film(item):
            then(None)
        elif item.is_folder:
            self.film(item, then)
        else:
            then(item)

    def activate_title(self):
        """Double-click or Enter: plays a video or a movie whose folder holds just one, opens any other folder."""
        if item := self.current:
            self.with_video(item, lambda video: self.play(video) if video else self.open(item))

    def play_with(self, app_id):
        if item := self.current:
            self.with_video(item, lambda video: video and self.play(video, players.find(app_id, video.name)))

    def player_for(self, name):
        return players.find(self.settings.get("player"), name) or players.default(name)

    def play(self, video, app=None):
        app = app or self.player_for(video.name)
        if not app:
            return self.toasts.add_toast(Adw.Toast(title="No video player is installed"))
        name = GLib.markup_escape_text(app.get_name())
        token = self.get_display().get_app_launch_context().get_startup_notify_id(app, [Gio.File.new_for_path(video.file)])
        try:
            players.play(app, video.file, token, lambda: later(self.toasts.add_toast, Adw.Toast(title=f"{name} closed with an error")))
        except OSError as e:
            return self.toasts.add_toast(Adw.Toast(title=f"Couldn’t start {name}: {GLib.markup_escape_text(e.strerror)}"))
        self.toasts.add_toast(Adw.Toast(title=f"Sent to {name}", timeout=2))

    def choose_player(self, app_id):
        self.player_action.set_state(GLib.Variant("s", app_id))
        self.save(player=app_id)
        if self.current:
            self.offer(self.current, self.films.get(self.current.path, self.current))

    def player_menu(self, name):
        kind = players.content_type(name)
        if kind not in self.menus:
            once, always, found = Gio.Menu(), Gio.Menu(), players.installed(name)
            usual = players.default(name)
            choices = [("", f"System default ({usual.get_name()})" if usual else "System default"), *((a.get_id(), a.get_name()) for a in found)]
            for app_id, text in choices:
                for menu, action in ((once, "win.play-with"), (always, "win.player")):
                    if app_id or menu is always:
                        line = Gio.MenuItem.new(text, None)
                        line.set_action_and_target_value(action, GLib.Variant("s", app_id))
                        menu.append_item(line)
            menu = self.menus[kind] = Gio.Menu()
            menu.append_section("Play once with", once)
            menu.append_section("Always play with", always)
        return self.menus[kind]

    def context_menu(self, position, cell, x, y):
        if position >= len(self.store):
            return
        self.view.scroll_to(position, Gtk.ListScrollFlags.SELECT | Gtk.ListScrollFlags.FOCUS, None)
        item = self.current
        spot = cell.compute_point(self.toasts, Graphene.Point().init(x, y))[1]

        def show(video):
            if self.current is not item:
                return
            menu, main = Gio.Menu(), Gio.Menu()
            if video:
                main.append("Play", "win.activate")
            if item.is_folder:
                main.append("Open folder", "win.open")
            menu.append_section(None, main)
            if video:
                menu.append_submenu("Player", self.player_menu(video.name))
            popover = Gtk.PopoverMenu(menu_model=menu, has_arrow=False, halign=Gtk.Align.START)
            popover.set_parent(self.toasts)
            box = Gdk.Rectangle()
            box.x, box.y, box.width, box.height = int(spot.x), int(spot.y), 1, 1
            popover.set_pointing_to(box)
            popover.connect("closed", lambda p: later(lambda: (p.unparent(), self.focus_titles())))  # after the chosen action has run
            popover.popup()
        self.with_video(item, show)

    # About

    def about(self):
        """Credits TMDB, with the notice and logo its terms ask for in anything that uses its API."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, css_classes=["about"])
        box.append(Gtk.Image(icon_name=APP_ID, pixel_size=64, halign=Gtk.Align.START))
        box.append(Gtk.Label(label="Movies and TV shows from your NAS.", xalign=0, wrap=True))
        logo = Gtk.Picture(file=Gio.File.new_for_path(os.path.join(HERE, "tmdb.svg")), alternative_text="TMDB")
        box.append(Adw.Clamp(child=logo, maximum_size=130, halign=Gtk.Align.START))
        box.append(Gtk.Label(label=f"{CREDIT} {NOTICE}", use_markup=True, xalign=0, wrap=True, css_classes=["dim"]))
        view = Adw.ToolbarView(content=box)
        view.add_top_bar(Adw.HeaderBar())
        Adw.Dialog(title="About Media Shelf", child=view, content_width=420).present(self)

    # Settings

    def save(self, **changes):
        self.settings.update(changes)
        write_settings(self.settings)

    def closing(self, _):
        self.save(size=list(self.get_default_size()), maximized=self.is_maximized())
        return False


class App(Adw.Application):
    __gtype_name__ = "ShelfApp"

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.get_style_manager().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        css = Gtk.CssProvider()
        css.load_from_path(os.path.join(HERE, "style.css"))
        # Above the user's own gtk.css, where COSMIC writes its theme colours: the shelf keeps its green.
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
        for action, keys in {"win.refresh": ["F5", "<Ctrl>r"], "win.search": ["<Ctrl>f"], "win.back": ["<Alt>Left"],
                             "win.library::movies": ["<Ctrl>1"], "win.library::tv": ["<Ctrl>2"],
                             "window.close": ["<Ctrl>w", "<Ctrl>q"]}.items():
            self.set_accels_for_action(action, keys)

    def do_activate(self):
        window = self.get_active_window() or Window(self, read_settings())
        window.present()


if __name__ == "__main__":
    GLib.set_prgname(APP_ID)  # the Wayland app id, which ties the window to its launcher entry and icon
    sys.exit(App(application_id=APP_ID).run(sys.argv))

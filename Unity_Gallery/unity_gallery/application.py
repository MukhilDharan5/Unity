"""Native libadwaita gallery. Browsing never downloads original media."""
import argparse
import base64
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from .client import Client

DATA = Path(__file__).parent / "data"


def button(icon, tooltip, callback):
    widget = Gtk.Button(icon_name=icon, tooltip_text=tooltip)
    widget.connect("clicked", callback)
    return widget


def date_text(value):
    try:
        return datetime.fromtimestamp(value / 1000).strftime("%d %b %Y")
    except (ValueError, TypeError, OverflowError, OSError):
        return "Photo or video"


class Item(GObject.Object):
    def __init__(self, data):
        super().__init__()
        self.data = data
        self.key = data["id"]


class Viewer(Adw.Window):
    def __init__(self, gallery, item):
        super().__init__(transient_for=gallery, modal=True, title="Photo and video",
                         default_width=1000, default_height=760)
        self.gallery, self.item = gallery, item
        self.alive = True
        self.requests = []
        self.metadata = None
        self.texture = None
        self.media = None
        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)
        toolbar = Adw.ToolbarView()
        self.toasts.set_child(toolbar)
        header = Adw.HeaderBar()
        header.pack_start(button("go-previous-symbolic", "Back to gallery", lambda *_: self.close()))
        self.title_widget = Adw.WindowTitle(title="Loading original…", subtitle=date_text(item.data.get("timestamp")))
        header.set_title_widget(self.title_widget)
        self.copy_button = button("edit-copy-symbolic", "Copy original to clipboard", lambda *_: self.action("copy"))
        self.download_button = button("folder-download-symbolic", "Download original", lambda *_: self.action("get"))
        header.pack_end(self.download_button)
        header.pack_end(self.copy_button)
        self.info_toggle = Gtk.ToggleButton(icon_name="info-outline-symbolic", tooltip_text="Show information")
        header.pack_end(self.info_toggle)
        toolbar.add_top_bar(header)
        self.stack = Gtk.Stack(hexpand=True, vexpand=True)
        self.loading = Adw.StatusPage(title="Loading original", description="Fetching this item from your phone.")
        self.loading.set_child(Gtk.Spinner(spinning=True, halign=Gtk.Align.CENTER))
        self.stack.add_named(self.loading, "loading")
        self.picture = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN)
        self.picture.add_css_class("gallery-viewer")
        self.stack.add_named(self.picture, "image")
        self.video = Gtk.Video(autoplay=False, hexpand=True, vexpand=True)
        self.stack.add_named(self.video, "video")
        self.problem = Adw.StatusPage(icon_name="dialog-error-symbolic", title="Could not open this item")
        self.stack.add_named(self.problem, "error")
        self.info_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                               margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        self.info_box.append(Gtk.Label(label="Loading information…", wrap=True))
        info_scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=self.info_box)
        self.split = Adw.OverlaySplitView(content=self.stack, sidebar=info_scroll,
            sidebar_position=Gtk.PackType.END, show_sidebar=False,
            min_sidebar_width=260, max_sidebar_width=340)
        self.info_binding = self.info_toggle.bind_property("active", self.split, "show-sidebar", GObject.BindingFlags.BIDIRECTIONAL)
        condition = Adw.BreakpointCondition.parse("max-width: 700px")
        breakpoint = Adw.Breakpoint.new(condition)
        breakpoint.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(breakpoint)
        toolbar.set_content(self.split)
        self.connect("close-request", self.cleanup)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", lambda _, key, *_args: (self.close() or True) if key == Gdk.KEY_Escape else False)
        self.add_controller(keys)
        # These are the first requests for detailed metadata and original bytes.
        self.requests.append(gallery.client.request(gallery.device, "metadata", {"id": item.key}, self.got_metadata))
        self.requests.append(gallery.client.request(gallery.device, "open", {"id": item.key}, self.got_original))

    def got_metadata(self, result, error):
        if not self.alive:
            return
        child = self.info_box.get_first_child()
        while child:
            following = child.get_next_sibling()
            self.info_box.remove(child)
            child = following
        if error or not result or result.get("id") != self.item.key:
            self.info_box.append(Gtk.Label(label=error or "Information unavailable", wrap=True))
            return
        self.metadata = result
        name = result.get("name", "Video" if self.item.data.get("kind") == "video" else "Photo")
        self.title_widget.set_title(str(name))
        self.set_title(str(name))
        summary = Adw.PreferencesGroup(title="Information")
        self.info_box.append(summary)
        for key, title in (("name", "Name"), ("kind", "Type"), ("mime", "Format"), ("size", "Size"),
                           ("width", "Width"), ("height", "Height"), ("duration", "Duration (ms)")):
            if key in result:
                value = str(result[key])
                if key == "size":
                    try:
                        amount = int(result[key])
                        value = GLib.format_size(amount) if amount >= 0 else "Unknown"
                    except (ValueError, TypeError, OverflowError):
                        value = "Unknown"
                summary.add(Adw.ActionRow(title=title, subtitle=GLib.markup_escape_text(value), subtitle_selectable=True))
        if result.get("metadata_truncated"):
            self.info_box.append(Gtk.Label(label="Some lengthy fields exceed the information size limit.", wrap=True, xalign=0))
        for key, title in (("exif", "Camera and location"), ("video", "Video details"), ("media_store", "File details")):
            if isinstance(result.get(key), dict) and result[key]:
                group = Adw.PreferencesGroup(title=title)
                self.info_box.append(group)
                for field, value in sorted(result[key].items()):
                    row = Adw.ActionRow(title=GLib.markup_escape_text(field.replace("_", " ").capitalize()),
                        subtitle=GLib.markup_escape_text(str(value)), subtitle_selectable=True)
                    row.set_subtitle_lines(3)
                    group.add(row)

    def got_original(self, result, error):
        if not self.alive:
            return
        if error or not result or result.get("temporary") is not True:
            self.fail(error or "Update Unity on your computer and phone to view originals temporarily.")
            return
        path = result.get("received_path", "")
        if not isinstance(path, str) or not Path(path).is_absolute() or not Path(path).is_file():
            self.fail("The temporary original is no longer available. Open the item again.")
            return
        self.title_widget.set_subtitle("Original · temporary viewing copy")
        if self.item.data.get("kind") == "video":
            self.media = Gtk.MediaFile.new_for_filename(path)
            self.media.connect("notify::error", self.video_error)
            self.video.set_media_stream(self.media)
            self.stack.set_visible_child_name("video")
        else:
            # Large original images decode away from the GTK main loop.
            self.gallery.client.background(lambda: Gdk.Texture.new_from_filename(path), self.got_texture)

    def video_error(self, *_):
        if self.alive and self.media and self.media.get_error():
            self.fail("This video could not be played. Install the matching GStreamer codec or download it to open elsewhere.")

    def got_texture(self, texture, error):
        if not self.alive:
            return
        if error:
            self.fail(error)
        else:
            self.texture = texture
            self.picture.set_paintable(texture)
            self.stack.set_visible_child_name("image")

    def fail(self, message):
        self.problem.set_description(message)
        self.stack.set_visible_child_name("error")

    def action(self, action):
        control = self.copy_button if action == "copy" else self.download_button
        control.set_sensitive(False)
        self.toasts.add_toast(Adw.Toast(title="Copying original…" if action == "copy" else "Downloading original…"))
        def finished(result, error):
            if not self.alive:
                return
            control.set_sensitive(True)
            message = error or ("Copied. The temporary copy lasts until the clipboard changes." if action == "copy"
                                else "Downloaded to Unity’s received files.")
            self.toasts.add_toast(Adw.Toast(title=message, timeout=6))
        request = self.gallery.client.request(self.gallery.device, action, {"id": self.item.key}, finished)
        # Explicit Download and Copy have independent lifetimes: closing the
        # viewer must neither delete saved files nor clear the file clipboard.
        self.gallery.actions.append(request)
        self.gallery.actions = self.gallery.actions[-64:]

    def cleanup(self, *_):
        if self.alive:
            self.alive = False
            if self.media:
                self.media.pause()
            self.video.set_media_stream(None)
            self.media = None
            self.picture.set_paintable(None)
            self.texture = self.metadata = None
            self.title_widget.set_title("Photo and video")
            self.title_widget.set_subtitle("")
            self.set_title("Photo and video")
            for request in self.requests:
                self.gallery.client.cancel(request)
            self.requests.clear()
            while self.info_box.get_first_child():
                self.info_box.remove(self.info_box.get_first_child())
            if self.gallery.viewer is self:
                self.gallery.viewer = None
        return False


class Window(Adw.ApplicationWindow):
    def __init__(self, app, client=None, preferred=None):
        super().__init__(application=app, title="Unity Gallery", default_width=1050, default_height=780)
        self.client = client or Client()
        self.preferred = preferred
        self.device = None
        self.devices = []
        self.generation = 0
        self.items = []
        self.bound = {}
        self.cache = OrderedDict()
        self.inflight = {}
        self.actions = []
        self.list_request = None
        self.viewer = None
        self.busy = self.scanning = False
        self.alive = True
        self.next_page = None
        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)
        toolbar = Adw.ToolbarView()
        self.toasts.set_child(toolbar)
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title="Unity Gallery", subtitle="Photos and videos"))
        self.refresh = button("view-refresh-symbolic", "Refresh gallery", lambda *_: self.scan(True))
        header.pack_end(self.refresh)
        self.device_picker = Gtk.DropDown(model=Gtk.StringList.new([]), tooltip_text="Choose phone")
        self.device_picker.connect("notify::selected", self.device_changed)
        header.pack_start(self.device_picker)
        toolbar.add_top_bar(header)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        filter_bar = Gtk.Box(spacing=12, margin_start=20, margin_end=20, margin_top=12, margin_bottom=6)
        self.subtitle = Gtk.Label(label="Connect your phone to browse", xalign=0, hexpand=True,
                                  ellipsize=Pango.EllipsizeMode.END)
        self.subtitle.add_css_class("dim-label")
        filter_bar.append(self.subtitle)
        self.filter_picker = Gtk.DropDown(model=Gtk.StringList.new(["All media", "Photos", "Videos"]))
        self.filter_picker.connect("notify::selected", lambda *_: self.apply_filter())
        filter_bar.append(self.filter_picker)
        content.append(filter_bar)
        self.stack = Gtk.Stack(vexpand=True)
        content.append(self.stack)
        self.status = Adw.StatusPage(icon_name="org.unityconnect.Gallery", title="Your phone’s gallery",
            description="Pair your phone in Unity and enable Photos and videos and File transfer.")
        self.stack.add_named(self.status, "status")
        self.store = Gio.ListStore.new(Item)
        selection = Gtk.SingleSelection(model=self.store, autoselect=False, can_unselect=True)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self.setup_tile)
        factory.connect("bind", self.bind_tile)
        factory.connect("unbind", self.unbind_tile)
        self.grid = Gtk.GridView(model=selection, factory=factory, min_columns=2, max_columns=8,
                                 single_click_activate=True)
        self.grid.add_css_class("gallery-grid")
        self.grid.connect("activate", self.open_item)
        self.scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=self.grid, vexpand=True)
        self.stack.add_named(self.scroller, "grid")
        self.more = Gtk.Button(label="Load more", halign=Gtk.Align.CENTER, margin_top=6, margin_bottom=12, visible=False)
        self.more.connect("clicked", lambda *_: self.load_page())
        content.append(self.more)
        toolbar.set_content(content)
        self.connect("close-request", self.cleanup)
        self.thumb_timer = GLib.timeout_add(120, self.load_visible)
        self.scan_timer = GLib.timeout_add_seconds(5, self.scan)
        self.scan()

    def setup_tile(self, factory, cell):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        overlay = Gtk.Overlay(width_request=144, height_request=144)
        overlay.add_css_class("gallery-tile")
        picture = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.COVER, height_request=144)
        overlay.set_child(picture)
        icon = Gtk.Image(icon_name="image-x-generic-symbolic", pixel_size=32)
        overlay.add_overlay(icon)
        badge = Gtk.Image(icon_name="media-playback-start-symbolic", halign=Gtk.Align.END, valign=Gtk.Align.END)
        badge.add_css_class("gallery-badge")
        overlay.add_overlay(badge)
        box.append(overlay)
        caption = Gtk.Label(ellipsize=Pango.EllipsizeMode.END)
        caption.add_css_class("gallery-caption")
        box.append(caption)
        cell.set_child(box)
        cell.widgets = (picture, icon, badge, caption)

    def bind_tile(self, factory, cell):
        item = cell.get_item()
        picture, icon, badge, caption = cell.widgets
        picture.set_paintable(self.cache.get(item.key))
        icon.set_visible(item.key not in self.cache)
        badge.set_visible(item.data.get("kind") == "video")
        caption.set_label(date_text(item.data.get("timestamp")))
        cell.get_child().set_tooltip_text(("Video · " if item.data.get("kind") == "video" else "Photo · ") + caption.get_label())
        self.bound[item.key] = cell

    def unbind_tile(self, factory, cell):
        item = cell.get_item()
        if item and self.bound.get(item.key) is cell:
            self.bound.pop(item.key, None)
        cell.widgets[0].set_paintable(None)

    def load_visible(self):
        if not self.alive:
            return False
        if not self.device or self.stack.get_visible_child_name() != "grid":
            return True
        visible = []
        for key, cell in tuple(self.bound.items()):
            # GridView may bind off-screen overscan items. Request only tiles
            # intersecting the actual viewport, not every factory-bound tile.
            okay, bounds = cell.get_child().compute_bounds(self.scroller)
            if okay and bounds.get_y() < self.scroller.get_height() and bounds.get_y() + bounds.get_height() > 0:
                visible.append(key)
        for key in visible:
            if len(self.inflight) >= 2:
                break
            if key in self.cache or key in self.inflight:
                continue
            generation = self.generation
            def finished(result, error, key=key, generation=generation):
                if generation != self.generation:
                    return
                self.inflight.pop(key, None)
                if error or not result or result.get("id") != key:
                    # Keep an in-memory failure sentinel; a refresh retries it.
                    self.cache[key] = None
                    return
                try:
                    preview = result["preview"]
                    if (preview.get("mime") != "image/jpeg" or not 0 < preview["width"] <= 320
                            or not 0 < preview["height"] <= 320 or len(preview["data"]) > 44000):
                        raise ValueError("Invalid thumbnail")
                    encoded = base64.b64decode(preview["data"], validate=True)
                    texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(encoded))
                    if texture.get_width() > 320 or texture.get_height() > 320:
                        raise ValueError("Thumbnail exceeds size limit")
                    self.cache[key] = texture
                    self.cache.move_to_end(key)
                    # Only the small recent working set stays in RAM.
                    while len(self.cache) > 96:
                        self.cache.popitem(last=False)
                    cell = self.bound.get(key)
                    if cell:
                        cell.widgets[0].set_paintable(texture)
                        cell.widgets[1].set_visible(False)
                except Exception:
                    self.cache[key] = None
            self.inflight[key] = self.client.request(self.device, "preview", {"id": key, "edge": 256}, finished)
        return True

    def scan(self, force=False):
        if not self.alive or self.scanning:
            return self.alive
        self.scanning = True
        def finished(devices, error):
            if not self.alive:
                return
            if error or not devices:
                self.scanning = False
                self.reset()
                self.devices = []
                self.device_picker.set_model(Gtk.StringList.new([]))
                self.show_status("Gallery unavailable" if error else "Connect your phone",
                    error or "Enable Photos and videos and File transfer in Unity on your phone.")
                return
            previous = self.device
            current = next((d for d in devices if d["path"] == previous or not previous and d["id"] == self.preferred), devices[0])
            self.devices = devices
            self.device_picker.set_model(Gtk.StringList.new([d["name"] for d in devices]))
            self.device_picker.set_selected(devices.index(current))
            self.scanning = False
            if force or current["path"] != previous:
                self.select_device(current["path"])
        self.client.scan(finished)
        return True

    def device_changed(self, *_):
        index = self.device_picker.get_selected()
        if not self.scanning and index < len(self.devices):
            path = self.devices[index]["path"]
            if path != self.device:
                self.select_device(path)

    def reset(self):
        self.generation += 1
        if self.viewer:
            self.viewer.close()
        self.client.cancel(self.list_request)
        for request in self.inflight.values():
            self.client.cancel(request)
        self.inflight.clear()
        self.cache.clear()
        self.items.clear()
        self.store.remove_all()
        self.device = None
        self.busy = False
        self.next_page = None
        self.more.set_visible(False)

    def select_device(self, path):
        self.reset()
        self.device = path
        self.show_status("Loading gallery", "Reading the list of photos and videos…")
        self.load_page()

    def load_page(self):
        if self.busy or not self.device:
            return
        self.busy = True
        self.more.set_sensitive(False)
        generation = self.generation
        data = dict(self.next_page or {}, summary_only=True)
        def finished(result, error):
            if generation != self.generation:
                return
            self.busy = False
            self.more.set_sensitive(True)
            if error or not result:
                if self.items:
                    self.toasts.add_toast(Adw.Toast(title=error or "Could not load more items"))
                else:
                    self.show_status("Could not load gallery", error or "Try Refresh.")
                return
            if not result.get("temporary_view_supported") or not result.get("metadata_supported"):
                self.show_status("Update Unity on your phone", "This gallery needs the companion’s temporary viewing and metadata support.")
                return
            known = {item.key for item in self.items}
            for item in result.get("items", [])[:60]:
                key = item.get("id")
                if isinstance(key, str) and len(key) == 32 and key not in known:
                    self.items.append(Item(item))
                    known.add(key)
            self.next_page = {"image_offset": result.get("image_offset", 0), "video_offset": result.get("video_offset", 0)} if result.get("has_more") else None
            self.more.set_visible(bool(self.next_page))
            self.apply_filter()
        self.list_request = self.client.request(self.device, "list", data, finished)

    def apply_filter(self):
        if not hasattr(self, "store"):
            return
        choice = self.filter_picker.get_selected()
        filtered = [item for item in self.items if choice == 0 or item.data.get("kind") == ("image" if choice == 1 else "video")]
        self.store.splice(0, self.store.get_n_items(), filtered)
        self.subtitle.set_label(f"{len(self.items)} photos and videos · Originals stay on your phone")
        if filtered:
            self.stack.set_visible_child_name("grid")
        else:
            self.show_status("No items to show", "Choose another filter, load more, or update photo and video access on your phone.")

    def show_status(self, title, description):
        self.status.set_title(title)
        self.status.set_description(description)
        self.stack.set_visible_child_name("status")

    def open_item(self, grid, position):
        if not self.device:
            return
        item = self.store.get_item(position)
        if item:
            if self.viewer:
                self.viewer.close()
            self.viewer = Viewer(self, item)
            self.viewer.present()

    def cleanup(self, *_):
        if self.alive:
            self.reset()
            self.alive = False
            GLib.source_remove(self.thumb_timer)
            GLib.source_remove(self.scan_timer)
            self.client.close()
        return False


class Application(Adw.Application):
    def __init__(self, preferred=None):
        super().__init__(application_id="org.unityconnect.Gallery")
        self.preferred = preferred

    def do_activate(self):
        window = self.get_active_window()
        if window is None:
            css = Gtk.CssProvider()
            css.load_from_path(str(DATA / "style.css"))
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            window = Window(self, preferred=self.preferred)
        window.present()


def main():
    parser = argparse.ArgumentParser(description="Unity Gallery — photos and videos from a paired phone")
    parser.add_argument("--device", help="Initially select a Unity device ID")
    args = parser.parse_args()
    return Application(args.device).run([sys.argv[0]])

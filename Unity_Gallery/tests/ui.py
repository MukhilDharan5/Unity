#!/usr/bin/env python3
"""Exercise the native viewport, viewer and media lifetimes without a phone."""
import base64
from pathlib import Path
import shutil
import sys
import tempfile
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from unity_gallery.application import Application, Window
from unity_gallery.client import Request
from gi.repository import Gio, GLib, Gtk, Graphene, Gdk, Adw

FIXTURE = ROOT.parent / 'Unity_Linux/tests/fixtures/preview.jpg'
preview = {'mime':'image/jpeg', 'width':256, 'height':192,
           'data':base64.b64encode(FIXTURE.read_bytes()).decode()}
artifacts = ROOT / 'screenshots'
artifacts.mkdir(exist_ok=True)

class FakeClient:
    def __init__(self):
        self.commands = []
        self.cancelled = []
        self.saved = []
        self.closed = False
        self.temp = tempfile.TemporaryDirectory(prefix='unity-gallery-ui-')
        self.requests = []

    def scan(self, callback):
        GLib.idle_add(lambda: callback([{'id':'a'*32, 'path':'/phone', 'name':'Test phone'}], None))

    def background(self, work, callback):
        def deliver():
            try:
                result = work()
            except Exception as error:
                callback(None, str(error))
            else:
                callback(result, None)
            return False
        GLib.idle_add(deliver)

    def request(self, device, action, data, callback):
        self.commands.append((action, data))
        request = Request()
        request.path = f'/operation/{len(self.commands)}'
        request.action = action
        self.requests.append(request)
        def deliver():
            if request.cancelled.is_set():
                return False
            if action == 'list':
                offset = data.get('image_offset', 0)
                result = {'items':[{'id':f'{n:032x}', 'kind':'video' if n % 3 == 1 else 'image',
                          'timestamp':1770000000000 - n * 100000} for n in range(offset, offset+60)],
                          'metadata_supported':True, 'temporary_view_supported':True,
                          'has_more':offset == 0, 'image_offset':offset+60, 'video_offset':0}
            elif action == 'preview':
                result = {'id':data['id'], 'preview':preview}
            elif action == 'metadata':
                result = {'id':data['id'], 'name':'Original photo.jpg', 'size':FIXTURE.stat().st_size,
                          'width':256, 'height':192, 'kind':'image', 'mime':'image/jpeg',
                          'exif':{'Model':'Test camera'}, 'media_store':{'relative_path':'DCIM/Camera'}}
            elif action == 'open':
                video = int(data['id'], 16) % 3 == 1
                path = Path(self.temp.name) / (data['id'] + ('.webm' if video else '.jpg'))
                shutil.copyfile(ROOT / 'tests/fixtures/clip.webm' if video else FIXTURE, path)
                request.file = path
                result = {'temporary':True, 'received_path':str(path)}
            else:
                result = {'state':'copied' if action == 'copy' else 'transferred'}
                self.saved.append(action)
            callback(result, None)
            return False
        GLib.timeout_add(30, deliver)
        return request

    def cancel(self, request):
        if request:
            self.cancelled.append(request)
            request.cancelled.set()
            if hasattr(request, 'file'):
                request.file.unlink(missing_ok=True)

    def close(self):
        self.closed = True
        self.temp.cleanup()

failures = []
completed = False
win = None
client = FakeClient()

class App(Application):
    def __init__(self):
        super().__init__()
        self.set_application_id('org.unityconnect.Gallery.Test')
        self.set_flags(Gio.ApplicationFlags.NON_UNIQUE)

    def do_activate(self):
        def start():
            global win
            Gtk.Settings.get_default().set_property('gtk-enable-animations', False)
            Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_LIGHT)
            provider = Gtk.CssProvider()
            provider.load_from_path(str(ROOT / 'unity_gallery/data/style.css'))
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            win = Window(self, client)
            win.present()
            later(lambda: len(win.cache) >= 18, initial)
        guarded(start)

app = App()

def guarded(callback):
    try:
        callback()
    except Exception:
        failures.append(traceback.format_exc())
        if win:
            win.cleanup()
        app.quit()
    return False

def later(predicate, callback, remaining=100):
    def check():
        nonlocal remaining
        try:
            if predicate():
                return guarded(callback)
            remaining -= 1
            assert remaining > 0, 'Timed out waiting for gallery UI'
            return True
        except Exception:
            failures.append(traceback.format_exc())
            if win:
                win.cleanup()
            app.quit()
            return False
    GLib.timeout_add(60, check)

def capture(window, name):
    window.get_child().allocate(window.get_width(), window.get_height(), -1, None)
    snapshot = Gtk.Snapshot()
    Gtk.WidgetPaintable.new(window).snapshot(snapshot, window.get_width(), window.get_height())
    node = snapshot.to_node()
    if node is None:
        snapshot = Gtk.Snapshot()
        window.snapshot_child(window.get_child(), snapshot)
        node = snapshot.to_node()
    assert node is not None
    # Native window backgrounds are normally painted by the compositor; the
    # child-tree fallback needs that background included in the exported PNG.
    composite = Gtk.Snapshot()
    found, color = window.get_style_context().lookup_color('window_bg_color')
    if not found:
        color = Gdk.RGBA()
        color.parse('#fafafa')
    rect = Graphene.Rect().init(0, 0, window.get_width(), window.get_height())
    composite.append_color(color, rect)
    composite.append_node(node)
    texture = window.get_renderer().render_texture(composite.to_node(), Graphene.Rect().init(0, 0, window.get_width(), window.get_height()))
    texture.save_to_png(str(artifacts / name))

def initial():
    assert len(win.items) == 60
    assert all(action in ('list','preview') for action, _ in client.commands), 'Browsing fetched metadata or originals'
    assert client.commands[0][1] == {'summary_only':True}
    assert 0 < len(win.cache) < 60, 'Off-screen thumbnails were eagerly fetched'
    assert len(win.inflight) <= 2
    capture(win, 'gallery.png')
    before = len(win.cache)
    adjustment = win.scroller.get_vadjustment()
    adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
    later(lambda: len(win.cache) > before, scrolled)

def scrolled():
    assert len(win.cache) < 60
    win.more.emit('clicked')
    later(lambda: len(win.items) == 120, loaded_more)

def loaded_more():
    assert client.commands[-1][0] in ('list','preview')
    win.open_item(win.grid, 0)
    later(lambda: win.viewer and win.viewer.metadata and win.viewer.texture, opened)

def opened():
    viewer = win.viewer
    assert viewer.stack.get_visible_child_name() == 'image'
    assert viewer.texture.get_width() == 256
    assert [action for action, _ in client.commands if action in ('open','metadata')] == ['metadata','open']
    viewer.info_toggle.set_active(True)
    GLib.timeout_add(250, lambda: guarded(viewer_checks))

def viewer_checks():
    viewer = win.viewer
    print('Viewer information:', viewer.info_toggle.get_active(), viewer.split.get_show_sidebar(), viewer.split.get_collapsed(), flush=True)
    assert viewer.split.get_show_sidebar(), 'Information toggle did not reveal metadata'
    capture(viewer, 'viewer.png')
    viewer.action('copy')
    viewer.action('get')
    later(lambda: client.saved == ['copy','get'], copied)

def copied():
    viewer = win.viewer
    original = next(r.file for r in viewer.requests if hasattr(r, 'file'))
    assert original.exists()
    viewer.close()
    assert not original.exists(), 'Closing the viewer retained temporary original bytes'
    assert viewer.metadata is None and viewer.texture is None
    assert {r.action for r in client.cancelled} >= {'open','metadata'}
    assert not any(r.action in ('copy','get') for r in client.cancelled)
    win.open_item(win.grid, 1)
    later(lambda: win.viewer and win.viewer.media and win.viewer.media.is_prepared(), video_opened)

def video_opened():
    viewer = win.viewer
    assert viewer.stack.get_visible_child_name() == 'video'
    assert viewer.video.get_media_stream() is viewer.media
    assert not viewer.media.get_error(), viewer.media.get_error()
    original = Path(viewer.media.get_file().get_path())
    assert original.read_bytes() == (ROOT / 'tests/fixtures/clip.webm').read_bytes()
    viewer.close()
    assert not original.exists() and viewer.video.get_media_stream() is None
    win.filter_picker.set_selected(2)
    assert all(win.store.get_item(n).data['kind'] == 'video' for n in range(win.store.get_n_items()))
    # A periodic scan must not reset selection, expire tokens or close a viewer.
    generation = win.generation
    win.scan()
    later(lambda: not win.scanning, lambda: compact(generation))

def compact(generation):
    assert win.generation == generation
    win.filter_picker.set_selected(0)
    win.set_default_size(390, 720)
    win.present()
    later(lambda: win.get_width() <= 450, finish)

def finish():
    global completed
    completed = True
    capture(win, 'gallery-compact.png')
    assert win.get_width() <= 450
    assert win.grid.get_width() <= win.get_width()
    win.cleanup()
    assert client.closed and not win.cache and not win.items
    app.quit()

app.run([])
if failures:
    raise AssertionError('\n'.join(failures))
assert completed, 'UI checks never completed'
print('PASS: viewport thumbnails, pagination, click-only originals/metadata, photo/video viewing and cleanup, explicit copy/download, filters and compact layout')

"""Owner-authorized Unity D-Bus client. All I/O runs away from GTK's thread."""
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from gi.repository import Gio, GLib

BUS = "org.unityconnect"
ROOT = "/org/unityconnect/Manager"
MANAGER = "org.unityconnect.Manager1"
DEVICE = "org.unityconnect.Device1"
OPERATION = "org.unityconnect.Operation1"


class Request:
    def __init__(self):
        self.cancelled = threading.Event()
        self.path = None


class Client:
    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="unity-gallery")
        self.bus = None
        self.lock = threading.Lock()
        self.closed = False

    def call(self, path, interface, method, signature=None, args=()):
        with self.lock:
            if self.closed:
                raise RuntimeError("Gallery connection closed")
            if self.bus is None or self.bus.is_closed():
                address = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
                self.bus = Gio.DBusConnection.new_for_address_sync(address,
                    Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT |
                    Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
            bus = self.bus
        result = bus.call_sync(BUS, path, interface, method,
            GLib.Variant(signature, args) if signature else None,
            None, Gio.DBusCallFlags.NONE, 10000, None)
        return result.unpack()[0] if result.n_children() else None

    def background(self, work, callback):
        def finished(future):
            try:
                value, error = future.result(), None
            except Exception as failure:
                value, error = None, str(failure)
            def deliver():
                if not self.closed:
                    callback(value, error)
                return False
            GLib.idle_add(deliver)
        if not self.closed:
            self.pool.submit(work).add_done_callback(finished)

    def scan(self, callback):
        def work():
            access = json.loads(self.call(ROOT, MANAGER, "GetAccessStatus"))
            if not access.get("approved") or not {"read", "control"} <= set(access.get("scopes", [])):
                if not access.get("requested"):
                    self.call(ROOT, MANAGER, "RequestAccess", "(sas)", ("Unity Gallery", ["read", "control"]))
                raise RuntimeError("Approve Unity Gallery in Unity’s Access page, then press Refresh.")
            devices = []
            for path in self.call(ROOT, MANAGER, "ListDevices"):
                state = self.call(path, "org.freedesktop.DBus.Properties", "GetAll", "(s)", (DEVICE,))
                caps = json.loads(state.get("CapabilitiesJson", "[]"))
                photos = next((c for c in caps if c.get("id") == "photos"), {})
                if state.get("Connected") and photos.get("status") == "available":
                    detail = json.loads(self.call(path, DEVICE, "GetState"))
                    if not {"photos", "files"}.intersection(detail.get("disabled", [])):
                        devices.append({"path": path, "id": state["Id"], "name": state["Name"]})
            return devices
        self.background(work, callback)

    def request(self, device, action, data, callback):
        request = Request()
        def work():
            if request.cancelled.is_set():
                return None
            request.path = self.call(device, DEVICE, "Execute", "(sss)", ("photos", action, json.dumps(data)))
            if not re.fullmatch(r"/org/unityconnect/operations/o_[a-zA-Z0-9_]+", request.path):
                raise ValueError("Invalid Unity operation")
            deadline = None if action in ("open", "get", "copy") else time.monotonic() + 65
            try:
                while not request.cancelled.is_set() and (deadline is None or time.monotonic() < deadline):
                    state = json.loads(self.call(request.path, OPERATION, "GetState"))
                    if state["status"] == "completed":
                        if not isinstance(state.get("result"), dict):
                            raise ValueError("Invalid gallery response")
                        return state["result"]
                    if state["status"] in ("failed", "cancelled"):
                        raise RuntimeError(state.get("error") or "The gallery request failed")
                    request.cancelled.wait(.12)
                raise RuntimeError("Gallery request cancelled" if request.cancelled.is_set() else "Gallery request timed out")
            except Exception:
                self._cancel(request)
                raise
        self.background(work, lambda result, error: callback(result, error) if not request.cancelled.is_set() else None)
        return request

    def _cancel(self, request):
        if request.path:
            try:
                self.call(request.path, OPERATION, "Cancel")
            except Exception:
                pass

    def cancel(self, request):
        if request:
            request.cancelled.set()
            if not self.closed:
                self.pool.submit(self._cancel, request)

    def close(self):
        # Closing this private bus connection also releases originals after an
        # unexpected window exit; the daemon tracks its unique bus owner.
        with self.lock:
            self.closed = True
            if self.bus and not self.bus.is_closed():
                self.bus.close_sync(None)
        self.pool.shutdown(wait=False, cancel_futures=True)

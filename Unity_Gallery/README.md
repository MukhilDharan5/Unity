# Unity Gallery

Unity Gallery is a dedicated GTK 4/libadwaita application for photos and videos on a paired Android phone. Unity handles pairing, permissions and encrypted transport; the gallery uses its public, owner-authorized D-Bus API.

## Relationship to other Unity projects

Gallery is maintained in the [Unity hub](https://github.com/MukhilDharan5/Unity). [Unity Linux](https://github.com/MukhilDharan5/Unity_Linux) owns the daemon, authenticated transfers and temporary viewing lifecycle; [Unity Android](https://github.com/MukhilDharan5/Unity_Android) provides the phone's MediaStore listings and selected media. [Unity WellBeing](../Unity_WellBeing/README.md) is a separate desktop and Android application in the same hub. Use matching platform updates for Gallery's D-Bus and media operations.

- Browsing requests lightweight pages of up to 60 item IDs, types and dates. Load more continues through accessible media. Photos and videos can be filtered separately.
- Only thumbnails intersecting the viewport are requested, at most two at a time. Thumbnails have a 320-pixel/32 KiB protocol limit, a bounded memory cache, and no disk cache.
- Opening an item fetches its available MediaStore information, image EXIF or video metadata, plus the **verified full-resolution original**. Photos display in the app; videos play with GTK/GStreamer. Information is available from the viewer’s information button. Metadata is held in memory and cleared when the viewer closes.
- Viewing originals stay in private temporary storage. Closing the viewer, closing/crashing the gallery, disabling sharing, revoking its Unity access, or losing the authenticated transport releases the verified copy. After a daemon crash, abandoned viewing files are removed at its next startup. Incomplete transfers expire after two minutes without transfer activity or when their connection ends; unclaimed verified temporary files expire after two minutes.
- **Download original** explicitly creates a permanent copy in Unity’s received-file storage. Closing the viewer or clearing the clipboard preserves downloaded files. Existing files are never overwritten.
- **Copy original to clipboard** uses an independent private temporary file and the existing file clipboard owner. The original filename and bytes can be pasted repeatedly into a file manager. Replacing or clearing the clipboard removes that temporary copy; closing the viewer does not interrupt pasting.

The phone remains the source. No gallery action deletes or moves phone media. Available metadata depends on the media provider, Android permissions and redaction (including location restrictions). This does not recover information that Android withholds. Embedded fields are bounded to fit the operation response; the viewer labels size-limit omissions. Originals and ordinary file transfers have **no fixed application file-size or total-duration limit**. Files stream through bounded buffers and are verified before use. Available storage, filesystem limits and a working connection determine what can be transferred. Update the Linux daemon and Android companion together. A missing image decoder or GStreamer codec may prevent playback; Download still saves the original.

## Run

Install Python 3, PyGObject, GTK 4.12 or newer, libadwaita 1.4 or newer, and GTK’s GStreamer video backend/codecs. Clipboard support uses `wl-clipboard` on Wayland or `xclip` on X11. On Fedora the main packages are `python3-gobject gtk4 libadwaita wl-clipboard` and the GTK/GStreamer media packages appropriate to your distribution.

```sh
./run.sh
./run.sh --device DEVICE_ID
```

Run an updated Unity Linux daemon and Android companion from the adjacent checkouts. In the phone’s Unity settings enable **Photos and videos**, **File transfer**, and grant photo/video access. The installed launcher uses Unity’s verified-child access flow; source-only launches request approval in Unity’s **Access** page. The app uses a private D-Bus connection so ownership cleanup is independent of the connectivity window.

Install independently:

```sh
python3 install.py --prefix "$HOME/.local"
```

Or from `Unity_Linux`:

```sh
python3 scripts/install.py --component gallery
```

Both installers support `--destdir` for packaging. The installed `unity-gallery` launcher uses `unityctl launch-gallery` when Unity is installed, approving only its exact verified child process. The Linux installer accepts `--gallery-source` for a non-sibling checkout. The dedicated desktop launcher is **Unity Gallery**. Unity’s Gallery page opens it and passes the selected phone when available. Connectivity, media playback controls and ordinary file transfers remain in Unity.

## Validation

`/usr/bin/python3 tests/ui.py` exercises the real libadwaita grid and viewer with a deterministic client: viewport loading, scrolling, on-click metadata/original requests, temporary release, filtering and explicit save/copy. It needs a graphical GTK display, or GTK Broadway for headless execution. `Unity_Linux/tests/gallery_integration.py` covers real TLS/D-Bus original bytes, private viewing storage, operation ownership, cancellation, loss of access, clipboard lifetime and permanent downloads. Android `GalleryTest` covers lightweight listing, metadata, permissions, ordering and thumbnail routing.

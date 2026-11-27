#!/usr/bin/env python3
"""Install or stage Unity Gallery independently from the connectivity app."""
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--prefix", type=Path, default=Path.home() / ".local")
parser.add_argument("--destdir", type=Path)
args = parser.parse_args()
prefix = args.prefix.absolute()
if any(c in str(prefix) for c in '\n\r\t"\\=%'):
    parser.error("Unsupported prefix characters")
def write(path, content, mode=0o644):
    target = args.destdir / path.relative_to("/") if args.destdir else path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
    target.chmod(mode)
for source in (ROOT / "unity_gallery").rglob("*"):
    if source.is_file() and "__pycache__" not in source.parts:
        write(prefix / "share/unity-gallery/unity_gallery" / source.relative_to(ROOT / "unity_gallery"), source.read_text())
launcher = prefix / "bin/unity-gallery"
write(prefix / "share/unity-gallery/unity_gallery.py", 'from unity_gallery.application import main\nraise SystemExit(main())\n')
ctl = prefix / "libexec/unity/unityctl"
write(launcher, '#!/usr/bin/python3\nimport os, sys\nfrom pathlib import Path\nctl = ' + repr(str(ctl)) + '\nif Path(ctl).is_file():\n    os.execv(ctl, [ctl, "launch-gallery", *sys.argv[1:]])\nsys.path.insert(0, ' + repr(str(prefix / "share/unity-gallery")) + ')\nfrom unity_gallery.application import main\nraise SystemExit(main())\n', 0o755)

quoted = ('"' + ''.join('\\' + c if c in '"`$\\' else c for c in str(launcher)) + '"').replace('\\', '\\\\')
write(prefix / "share/applications/org.unityconnect.Gallery.desktop",
      (ROOT / "unity_gallery/data/org.unityconnect.Gallery.desktop").read_text().replace("Exec=unity-gallery", "Exec=" + quoted))
write(prefix / "share/icons/hicolor/scalable/apps/org.unityconnect.Gallery.svg",
      (ROOT / "unity_gallery/data/org.unityconnect.Gallery.svg").read_text())
for name in ("README.md", "LICENSE"):
    write(prefix / "share/doc/unity-gallery" / name, (ROOT / name).read_text())
print("Unity Gallery staged." if args.destdir else "Unity Gallery installed.")

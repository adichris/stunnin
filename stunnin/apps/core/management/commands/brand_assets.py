"""Build favicons, app icons and the web manifest from the Stunnin logo.

Source logo: static/brand/logo.jpeg (falls back to stunnin-music-logo.png, then a drawn placeholder).
Icon files that already exist (for example a favicon set exported by the designer) are kept;
pass --force to rebuild them from the logo. The manifest is always rewritten.
"""

import json

from django.conf import settings
from django.core.management.base import BaseCommand
from PIL import Image, ImageDraw

SUN = (255, 198, 26, 255)
BLACK = (0, 0, 0, 255)
GROOVE = (38, 38, 38, 255)


def draw_vinyl(size=1024):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = size / 2
    d.ellipse([0, 0, size - 1, size - 1], fill=BLACK)
    for r in range(int(size * 0.46), int(size * 0.2), -int(size * 0.018)):
        d.ellipse([c - r, c - r, c + r, c + r], outline=GROOVE, width=max(1, size // 300))
    label = size * 0.19
    d.ellipse([c - label, c - label, c + label, c + label], fill=SUN)
    hole = size * 0.022
    d.ellipse([c - hole, c - hole, c + hole, c + hole], fill=BLACK)
    return img


def draw_footprints(size=512):
    img = Image.new("RGBA", (size, size), SUN)
    d = ImageDraw.Draw(img)

    def foot(cx, cy, s, flip):
        d.ellipse([cx - 0.27 * s, cy - 0.2 * s, cx + 0.27 * s, cy + 0.55 * s], fill=BLACK)
        toes = [(-0.28, -0.42, 0.09), (-0.12, -0.52, 0.1), (0.07, -0.55, 0.11), (0.25, -0.46, 0.095)]
        for tx, ty, tr in toes:
            tx = -tx if flip else tx
            d.ellipse([cx + (tx - tr) * s, cy + (ty - tr) * s, cx + (tx + tr) * s, cy + (ty + tr) * s], fill=BLACK)

    foot(size * 0.36, size * 0.56, size * 0.36, False)
    foot(size * 0.66, size * 0.36, size * 0.36, True)
    return img


class Command(BaseCommand):
    help = "Build favicons and app icons (and placeholder logos if the real ones are missing)."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Overwrite icon files that already exist.")

    def handle(self, *args, force=False, **options):
        brand = settings.BASE_DIR / "static" / "brand"
        brand.mkdir(parents=True, exist_ok=True)
        logo_path = brand / "logo.jpeg"
        if not logo_path.exists():
            logo_path = brand / "stunnin-music-logo.png"
        steps_path = brand / "steps-logo.png"
        if not logo_path.exists():
            draw_vinyl().save(logo_path)
            self.stdout.write(self.style.WARNING("Drew a placeholder vinyl logo. Replace it with the client's file."))
        if not steps_path.exists():
            draw_footprints().save(steps_path)
            self.stdout.write(self.style.WARNING("Drew a placeholder STEPs footprints logo. Replace it with the client's file."))

        logo = Image.open(logo_path).convert("RGBA")
        side = max(logo.size)
        square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        square.paste(logo, ((side - logo.width) // 2, (side - logo.height) // 2))

        def save(img, name, **kw):
            path = brand / name
            if path.exists() and not force:
                return
            img.save(path, **kw)
            self.stdout.write(f"Wrote {name}")

        def sized(px):
            return square.resize((px, px), Image.Resampling.LANCZOS)

        save(sized(48), "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
        save(sized(16), "favicon-16x16.png")
        save(sized(32), "favicon-32x32.png")
        save(sized(180).convert("RGB"), "apple-touch-icon.png")
        save(sized(192), "android-chrome-192x192.png")
        save(sized(512), "android-chrome-512x512.png")
        manifest = {
            "name": "Stunnin",
            "short_name": "Stunnin",
            "description": "Listen, watch, show up. New Ghanaian talent.",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#050506",
            "theme_color": "#0B0B0D",
            "icons": [
                {"src": "/static/brand/android-chrome-192x192.png", "sizes": "192x192", "type": "image/png"},
                {"src": "/static/brand/android-chrome-512x512.png", "sizes": "512x512", "type": "image/png"},
            ],
        }
        (brand / "manifest.webmanifest").write_text(json.dumps(manifest, indent=2))
        self.stdout.write(self.style.SUCCESS(f"Icons written to {brand}"))

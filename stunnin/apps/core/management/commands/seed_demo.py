"""Demo data: genres, 8 artists, 24 playable tracks, playlists, events, an open talent hunt, videos and logins.

Development only. Audio is generated with ffmpeg so the player really plays.
"""

import io
import os
import random
import subprocess
import tempfile
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import Permission
from django.core.files import File
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db.models import F
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont

from apps.accounts.models import User
from apps.catalog.models import (Artist, Follow, Genre, PlayEvent, Playlist, PlaylistTrack, ProcessingStatus,
                                 ReviewStatus, Track, Video)
from apps.catalog.processing import process_video
from apps.contests.models import Contestant, TalentHunt
from apps.core.media import ffmpeg_available
from apps.core.models import SiteConfig
from apps.events.models import Event, TicketType
from apps.payments.models import LedgerEntry

PASSWORD = "stunnin-demo-2026"
PALETTE = [(255, 198, 26), (0, 0, 0), (217, 164, 0), (38, 38, 38), (30, 127, 69), (192, 38, 45), (255, 246, 214), (178, 107, 0)]

GENRES = ["Afrobeats", "Hiplife", "Highlife", "Gospel", "Hip hop", "Amapiano", "Drill", "R&B"]
ARTISTS = [
    ("Ama Serwaa", "Kumasi", "Ashanti", ["Afrobeats", "R&B"], "twi,english", False),
    ("Kofi Blaq", "Accra", "Greater Accra", ["Hiplife", "Drill"], "twi,pidgin", False),
    ("Esi Gospel", "Cape Coast", "Central", ["Gospel"], "fante,english", False),
    ("Yaw Highlife", "Koforidua", "Eastern", ["Highlife"], "twi", False),
    ("Selasi Vibes", "Ho", "Volta", ["Afrobeats", "Amapiano"], "ewe,english", False),
    ("Nii Flows", "Tema", "Greater Accra", ["Hip hop"], "ga,english", False),
    ("Abena Junior", "Sunyani", "Bono", ["Gospel", "R&B"], "twi,english", True),
    ("Fuseini Drill", "Tamale", "Northern", ["Drill", "Hip hop"], "dagbani,hausa,english", False),
]
TITLES = [
    "Sunflower", "Kumasi Nights", "Harnessing", "Golden Hour", "Ayeeko", "Mo Ye Wo", "Road to the Stage", "Waakye Money",
    "Adom", "Ebe Ye Yie", "Palm Wine Wave", "Step Up", "Akwaaba", "Ocean Side", "Coast Vibes", "Dance Floor",
    "Tema Station", "Gyidie", "Asomdwee", "Morning Glory", "Northern Star", "Zongo Love", "Harmattan", "Final Verse",
]
# Placeholder lyrics written for the demo (every third song gets a set).
DEMO_LYRICS = [
    'Morning sun on the Accra road\nEvery step I take, I carry the load\nMama said keep your head up high\nThe sky is wide, the sky is wide\n\nWe dey rise, we dey rise\nFrom the street to the stage tonight\nWe dey rise, we dey rise\nHarness the talent, hold it tight\n\nTro-tro window, city lights\nWriting verses late at night\nOne more chorus, one more line\nThis is the moment, this is the time',
    "Hands up if you came to dance\nNobody here go miss the chance\nDrums dey knock, the bass dey roll\nFeel the rhythm in your soul\n\nSunflower, sunflower\nTurn your face to the light\nSunflower, sunflower\nWe go shine all night\n\nLeft foot, right foot, step it out\nThis is what the night's about",
    'Grace on grace when the road is long\nI lift my voice and I find my song\nEvery storm will pass away\nTomorrow is a brighter day\n\nAkwaaba to the joy within\nLet the celebration begin\nWe give thanks for the gift we hold\nMore than silver, more than gold',
]
NOTES = [261.63, 293.66, 329.63, 349.23, 392.0, 440.0, 493.88, 523.25]


def font(size):
    for name in ["arialbd.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf", "arial.ttf"]:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def image_bytes(text, size=(600, 600), bg=None, fg=None, circle=False):
    bg = bg or random.choice(PALETTE)
    luma = 0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]
    fg = fg or ((0, 0, 0) if luma > 140 else (255, 198, 26))
    img = Image.new("RGB", size, bg)
    d = ImageDraw.Draw(img)
    w, h = size
    if circle:
        # Portrait art is shown cropped to a circle: centre everything like a record label.
        cx, cy = w / 2, h / 2
        for i in range(4):
            r = min(w, h) * (0.47 - i * 0.04)
            d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=fg, width=max(2, w // 200))
        f = font(int(min(w, h) * 0.3))
        d.text((cx, cy), text, font=f, fill=fg, anchor="mm")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        return ContentFile(buf.getvalue(), name="img.jpg")
    for i in range(5):
        r = int(min(w, h) * (0.18 + i * 0.12))
        d.ellipse([w - r, h - r, w + r, h + r], outline=fg, width=3)
    f = font(int(min(w, h) / (6 if len(text) < 12 else 9)))
    words = text.split()
    lines, line = [], ""
    for word in words:
        trial = f"{line} {word}".strip()
        if d.textlength(trial, font=f) > w * 0.8 and line:
            lines.append(line)
            line = word
        else:
            line = trial
    lines.append(line)
    y = h * 0.15
    for ln in lines:
        d.text((w * 0.1, y), ln, font=f, fill=fg)
        y += f.size * 1.1
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return ContentFile(buf.getvalue(), name="img.jpg")


def ffmpeg(*args):
    subprocess.run([settings.FFMPEG_BINARY, "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


class Command(BaseCommand):
    help = "Create demo data (development only)."

    def add_arguments(self, parser):
        parser.add_argument("--flush", action="store_true", help="Wipe the database first")
        parser.add_argument("--force", action="store_true", help="Run even when DEBUG is off")

    def handle(self, *args, flush=False, force=False, **options):
        if not settings.DEBUG and not force:
            raise CommandError("seed_demo only runs with DEBUG on (or --force). Never run it on production data.")
        if not ffmpeg_available():
            raise CommandError("ffmpeg/ffprobe not found on PATH. Install ffmpeg first.")
        if flush:
            call_command("flush", interactive=False)
        elif Genre.objects.exists():
            raise CommandError("Data already exists. Use --flush to wipe and reseed.")
        random.seed(7)
        now = timezone.now()
        today = timezone.localdate()

        SiteConfig.load()
        SiteConfig.objects.filter(pk=1).update(contact_email="hello@stunnin.example.com", contact_phone="020 000 0000")
        SiteConfig.load().save()

        team = User.objects.create_superuser(phone="0200000001", email="team@stunnin.example.com", password=PASSWORD,
                                             display_name="Stunnin team")
        door = User.objects.create_user(phone="0200000002", password=PASSWORD, display_name="Door staff")
        door.user_permissions.add(Permission.objects.get(codename="check_in_tickets"))
        fan = User.objects.create_user(phone="0240000003", email="fan@example.com", password=PASSWORD, display_name="Kwame Fan")

        genres = {}
        for i, name in enumerate(GENRES):
            genres[name] = Genre.objects.create(name=name, slug=name.lower().replace(" ", "-").replace("&", "and"), sort_order=i)

        artists = []
        for i, (stage, town, region, gnames, langs, minor) in enumerate(ARTISTS):
            user = User.objects.create_user(phone=f"02400001{i:02d}", password=PASSWORD, display_name=stage)
            artist = Artist(
                user=user, stage_name=stage, hometown=town, region=region, languages=langs,
                bio=f"{stage} is a rising voice from {town}, blending {', '.join(gnames).lower()} with stories from home. Discovered at a STEPs talent night.",
                status=Artist.Status.APPROVED, approved_by=team, approved_at=now - timedelta(days=40 - i),
                is_featured=i < 4, is_verified=i in (0, 2), rights_confirmed_at=now,
                instagram=f"https://instagram.com/{stage.lower().replace(' ', '')}",
                payout_network=Artist.Network.MTN, payout_number=user.phone, payout_name=stage,
            )
            if minor:
                artist.is_minor = True
                artist.guardian_name = "Akosua Junior"
                artist.guardian_phone = "233245550000"
                artist.guardian_consent_at = now
                artist.payout_number = ""
                artist.payout_name = ""
            initials = "".join(w[0] for w in stage.split())[:2]
            bg = PALETTE[i % len(PALETTE)]
            artist.photo.save("p.jpg", image_bytes(initials, (600, 600), bg=bg, circle=True), save=False)
            artist.photo_thumb.save("t.jpg", image_bytes(initials, (300, 300), bg=bg, circle=True), save=False)
            artist.cover_image.save("c.jpg", image_bytes(stage, (1600, 500), bg=PALETTE[(i + 3) % len(PALETTE)]), save=False)
            artist.save()
            artist.genres.set([genres[g] for g in gnames])
            artists.append(artist)
        self.stdout.write("Artists created.")

        tracks = []
        with tempfile.TemporaryDirectory() as tmp:
            for i, title in enumerate(TITLES):
                artist = artists[i // 3]
                f1, f2, f3 = NOTES[i % 8], NOTES[(i + 2) % 8], NOTES[(i + 4) % 8]
                bpm = 1.5 + (i % 4) * 0.5
                expr = (f"0.22*sin(2*PI*{f1}*t)*(0.55+0.45*sin(2*PI*{bpm}*t))"
                        f"+0.16*sin(2*PI*{f2}*t)+0.12*sin(2*PI*{f3}*t)*(0.5+0.5*sin(2*PI*{bpm / 2}*t))")
                duration = 36 + (i % 5) * 4
                outs = {}
                for q, br in (("low", "64k"), ("high", "128k")):
                    out = os.path.join(tmp, f"{i}-{q}.m4a")
                    ffmpeg("-f", "lavfi", "-i", f"aevalsrc={expr}:s=44100:d={duration}", "-ac", "2", "-c:a", "aac", "-b:a", br, out)
                    outs[q] = out
                track = Track(
                    artist=artist, title=title, genre=artist.genres.first(), language=artist.language_list[0],
                    duration_seconds=duration, status=ReviewStatus.APPROVED, processing_status=ProcessingStatus.READY,
                    approved_by=team, approved_at=now - timedelta(days=30 - i), rights_confirmed_at=now,
                    release_date=today - timedelta(days=30 - i), is_explicit=(i % 11 == 5),
                    exclusive_until=today + timedelta(days=7) if i >= 20 else None,
                    featuring=("Ama Serwaa" if artist.stage_name == "Kofi Blaq" else "Kofi Blaq") if i == 4 else "",
                    lyrics=DEMO_LYRICS[(i // 3) % len(DEMO_LYRICS)] if i % 3 == 0 else "",
                )
                bg = PALETTE[(i * 3) % len(PALETTE)]
                track.cover_image.save("c.jpg", image_bytes(title, (1000, 1000), bg=bg), save=False)
                track.cover_thumb.save("t.jpg", image_bytes(title, (300, 300), bg=bg), save=False)
                with open(outs["low"], "rb") as fh:
                    track.audio_low.save("low.m4a", File(fh), save=False)
                with open(outs["high"], "rb") as fh:
                    track.audio_high.save("high.m4a", File(fh), save=False)
                with open(outs["high"], "rb") as fh:
                    track.audio_original.save("original.m4a", File(fh), save=False)
                track.save()
                tracks.append(track)
            self.stdout.write("24 tracks created with real audio.")

            # Plays over the last 30 days (for the studio chart), likes and follows.
            plays = []
            for track in tracks:
                n = random.randint(20, 140) if track.artist == artists[0] else random.randint(5, 60)
                for _ in range(n):
                    plays.append(PlayEvent(track=track, session_key=f"seed{random.randint(1, 10**9)}", listened_seconds=30, quality="low"))
            PlayEvent.objects.bulk_create(plays)
            for p in PlayEvent.objects.all().only("pk"):
                PlayEvent.objects.filter(pk=p.pk).update(created_at=now - timedelta(days=random.randint(0, 29), minutes=random.randint(0, 1400)))
            for track in tracks:
                Track.objects.filter(pk=track.pk).update(play_count=track.plays.count())
            for a in artists[:5]:
                Follow.objects.create(user=fan, artist=a)

            lists = [
                ("Fresh from the community", "New songs from STEPs artists this month.", tracks[-8:]),
                ("Gospel Sunday", "Praise and worship from rising voices.", [t for t in tracks if t.genre and t.genre.name == "Gospel"]),
                ("Hiplife Rising", "Hiplife and drill from the streets to the stage.", [t for t in tracks if t.genre and t.genre.name in ("Hiplife", "Drill", "Hip hop")]),
            ]
            for j, (title, desc, items) in enumerate(lists):
                pl = Playlist(title=title, description=desc, is_featured=True, sort_order=j, curated_by=team)
                pl.cover_image.save("c.jpg", image_bytes(title, (1000, 1000), bg=PALETTE[j]), save=False)
                pl.cover_thumb.save("t.jpg", image_bytes(title, (300, 300), bg=PALETTE[j]), save=False)
                pl.save()
                for pos, t in enumerate(items):
                    PlaylistTrack.objects.create(playlist=pl, track=t, position=pos)

            # Events
            events = []
            for k, (title, days, city, venue) in enumerate([
                ("STEPs Easter Home Coming", 18, "Kumasi", "Baba Yara Sports Stadium forecourt"),
                ("Stunnin Campus Jam", 40, "Cape Coast", "UCC Main Auditorium"),
            ]):
                start = (now + timedelta(days=days)).replace(hour=18, minute=0, second=0, microsecond=0)
                ev = Event(
                    title=title, description=f"{title}: a night of new music from Stunnin artists. Doors open at 5 pm.",
                    starts_at=start, ends_at=start + timedelta(hours=6), venue_name=venue, venue_address="Main entrance",
                    city=city, gps_address="AK-039-5028" if k == 0 else "CC-123-4567", status=Event.Status.PUBLISHED,
                    is_featured=k == 0, created_by=team,
                )
                ev.poster.save("p.jpg", image_bytes(title, (1200, 1500), bg=(255, 198, 26), fg=(0, 0, 0)), save=False)
                ev.save()
                ev.lineup.set(artists[k * 3:(k * 3) + 5])
                TicketType.objects.create(event=ev, name="Regular", price_ghs=Decimal("50.00"), quantity=300, sort_order=0)
                TicketType.objects.create(event=ev, name="VIP", price_ghs=Decimal("150.00"), quantity=40, max_per_order=4, sort_order=1,
                                          description="Front section and a meet-and-greet")
                events.append(ev)

            # Talent hunt
            hunt = TalentHunt(
                title="Stunnin Star Search 2027", description="Six rising artists. One stage at the Easter Home Coming. You decide.",
                rules="One payment can buy up to 500 votes. Votes count only after payment is confirmed.",
                sponsor_name="Golden Tree Drinks", vote_price_ghs=Decimal("1.00"), opens_at=now - timedelta(days=3),
                closes_at=now + timedelta(days=14), status=TalentHunt.Status.OPEN, show_live_tally=True,
                contestant_share_percent=Decimal("20"), prize_description="GHS 5,000, a single recorded by Stunnin Music and a headline slot.",
            )
            hunt.banner.save("b.jpg", image_bytes("Star Search", (1200, 1200), bg=(0, 0, 0), fg=(255, 198, 26)), save=False)
            hunt.save()
            for n, artist in enumerate(artists[:6], start=1):
                Contestant.objects.create(hunt=hunt, artist=artist, entry_track=artist.tracks.first(), number=n,
                                          vote_total=random.randint(20, 300))

            # Videos: an uploaded test clip (processed like a real upload) and YouTube links
            clip = os.path.join(tmp, "clip.mp4")
            ffmpeg("-f", "lavfi", "-i", "testsrc=duration=8:size=640x360:rate=25", "-f", "lavfi", "-i", "sine=frequency=440:duration=8",
                   "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", "-movflags", "+faststart", clip)
            video = Video(title="Easter Home Coming 2026 recap", kind=Video.Kind.EVENT_RECAP, source=Video.Source.UPLOAD,
                          event=events[0], status=ReviewStatus.APPROVED, approved_by=team, approved_at=now,
                          processing_status=ProcessingStatus.QUEUED)
            with open(clip, "rb") as fh:
                video.video_file.save("clip.mp4", File(fh), save=False)
            video.save()
            process_video(video)
            video.processing_status = ProcessingStatus.READY
            video.save()
        Video.objects.create(title="Sunflower (official video)", artist=artists[0], kind=Video.Kind.MUSIC_VIDEO,
                             source=Video.Source.YOUTUBE, youtube_id="jNQXAC9IVRw", status=ReviewStatus.APPROVED,
                             approved_by=team, approved_at=now)
        Video.objects.create(title="Kofi Blaq live at Campus Jam (full set)", artist=artists[1], kind=Video.Kind.FULL_SET,
                             source=Video.Source.YOUTUBE, youtube_id="jNQXAC9IVRw", status=ReviewStatus.APPROVED,
                             approved_by=team, approved_at=now)

        # Earnings for the demo artist so a payout can be requested straight away
        LedgerEntry.objects.create(artist=artists[0], amount_ghs=Decimal("42.50"), kind=LedgerEntry.Kind.TIP, description="Support from early fans (demo)")
        LedgerEntry.objects.create(artist=artists[0], amount_ghs=Decimal("18.00"), kind=LedgerEntry.Kind.VOTE_SHARE, description="Vote share (demo)")

        # A pending application for the review queue
        hopeful = User.objects.create_user(phone="0240000099", password=PASSWORD, display_name="Kojo Hopeful")
        pending = Artist(user=hopeful, stage_name="Kojo Hopeful", hometown="Takoradi", region="Western", status=Artist.Status.PENDING,
                         bio="Highlife guitarist looking for my first stage.", languages="fante,english", rights_confirmed_at=now)
        pending.photo.save("p.jpg", image_bytes("KH", (600, 600), circle=True), save=False)
        pending.photo_thumb.save("t.jpg", image_bytes("KH", (300, 300), circle=True), save=False)
        pending.save()

        Track.objects.filter(pk__in=[t.pk for t in tracks[:3]]).update(like_count=F("like_count") + 1)

        self.stdout.write(self.style.SUCCESS("\nDemo data ready. Logins (phone or email + password):"))
        rows = [
            ("Team (staff, admin)", "020 000 0001", team.email),
            ("Door staff (check-in only)", "020 000 0002", ""),
            ("Artist (Ama Serwaa)", "024 000 0100", ""),
            ("Fan", "024 000 0003", fan.email),
        ]
        for label, phone, email in rows:
            self.stdout.write(f"  {label:28} {phone:14} {email}")
        self.stdout.write(f"  Password for all: {PASSWORD}")

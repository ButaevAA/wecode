"""Everything topic-specific for one video: slug, image mapping, SCRIPT
(segments, captions, number cards) and the SHOT LIST (camera language).
Shared by shot_render.py (Blender) and build.py (edit/overlays).
For a new topic replace only this file and ./images/.

Captions: one string per line; words wrapped in *asterisks* are yellow (a
highlight may span several words); "" is a 40 px gap.

Image numbers refer to the SCRIPT table; IMAGES maps them to files.
Camera moves are expressed relative to the reference camera (the pose that
reproduces the source image exactly):

  rig   : the camera is parented to a pivot placed on the subject in 3D.
          rig_loc  (dx, dy, dz) in units of subject distance (+x right,
                    +y up, +z toward the viewer = dolly out)
          rig_rot  (pitch, yaw, roll) degrees around the subject = orbit
  cam_rot (tilt, pan) degrees: camera turning on its own axis
  lens   focal length mm (36 mm sensor on the 1920 px side)

Each move has start and end values; Bezier ease-in/out between them.
'subject' is the focus / pivot point in normalised image coords (x, y from
the top-left of the source image).
"""

IMAGES = {
    1: "1000025871.png",
    3: "1000025872.png",
    4: "1000025873.png",
    5: "1000025874.png",
    6: "1000025880.png",   # alt: 1000025875.png (darker grade) - awaiting choice
    7: "1000025876.png",
    9: "1000025878.png",
    10: "1000025879.png",
    12: "1000025881.png",
    13: "1000025882.png",
    # 2: missing (fallback: 1)   8: missing
}

FPS = 30
SLUG = "svet-ochishi"

# segment number -> caption lines and optional card (number, label, source)
SCRIPT = {
    1: dict(lines=["Qishda hamma uyda", "*svet bor...*"]),
    2: dict(lines=["...faqat sizning", "*podyezdingizda yo'q.*", "Nega?"]),
    3: dict(lines=["*Shaharda ham...*"]),
    4: dict(lines=["...*qishloqda ham:*", "telefon chirog'i va", "sovuq isitgich."]),
    5: dict(lines=["*2026-yil 24-yanvar:*", "bir kunlik rekord"],
            card=("283 mln", "kVt·soat elektr bir kunda", "Manba: Kun.uz, 27.01.2026")),
    6: dict(lines=["Stansiyalar ishlayapti.", "Muammo har doim ham", "*stansiyada emas.*"]),
    7: dict(lines=["*Soat 19:00.*", "Hamma bir vaqtda", "isitgich va choynak yoqadi."]),
    8: dict(lines=["Butun yuk mahalladagi", "*transformatorga* tushadi."]),
    9: dict(lines=["Ko'p tarmoqlar yillar oldin", "*kamroq uy uchun* qurilgan.", "Sim qiziydi..."]),
    10: dict(lines=["...*himoya ishlaydi* va", "ko'cha qorong'i."]),
    11: dict(lines=["Eng ko'p shikoyat aynan", "*shu haqida:*"],
             card=("17,4 ming", "simyog'och va transformator\nbo'yicha murojaat, 2025",
                   "Manba: Spot.uz, 16.10.2026")),
    12: dict(lines=["Yechim: *yangi transformator.*", "O'chish shikoyatlari kamaydi:"],
             card=("\u221249,7%", "14 ming murojaat, 2025", "Manba: Spot.uz, 16.10.2026")),
    13: dict(lines=["*Sizda qachon o'chadi?*", "Izohda yozing.", "", "Bu 60 sekund edi.",
                    "Keyingisida ko'rishguncha!"]),
}

# whip transitions: cut after segment N (6-8 frames centred on the cut)
WHIPS = {10: 8}

# (start s, end s, image number)
SEGMENTS = [
    (0.0, 3.5, 1), (3.5, 7.0, 2), (7.0, 10.5, 3), (10.5, 14.0, 8),
    (14.0, 19.5, 4), (19.5, 24.0, 5), (24.0, 29.0, 6), (29.0, 34.0, 7),
    (34.0, 38.5, 13), (38.5, 42.5, 9), (42.5, 48.0, 12), (48.0, 53.5, 10),
    (53.5, 60.0, 1),
]

SHOTS = {
    8: dict(
        img=7, lens=28, fstop=2.0,
        subject=(0.50, 0.565),          # upper glowing vents
        far=5.0,                         # far plane distance (m): sets DOF scale
        strength=0.62,                   # nearest point at (1-strength)*far
        start=dict(rig_loc=(0, 0.0, 0.0), rig_rot=(1.0, -5.0, 0.0), cam_rot=(0, 0), lens=28),
        end=dict(rig_loc=(0, 0.0, -0.04), rig_rot=(-0.5, 5.0, 0.0), cam_rot=(0, 0), lens=28),
        zoom=1.07,                       # extra crop so moves never reveal overscan seams
        handheld=0.0,
    ),
}

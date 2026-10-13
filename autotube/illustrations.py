"""Free, offline scene illustrations made with Pillow.

These are deterministic procedural illustrations, not a text-to-image AI model.
Russian and English scene keywords select a visual theme; the script and seed
vary its composition. Images deliberately contain no lettering or captions.
"""

from __future__ import annotations

import hashlib
import math
import random
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter


_KEYWORDS = {
    "lighthouse": ("маяк", "lighthouse", "смотрител"),
    "space": ("космос", "космич", "звездол", "звёздол", "планет", "галакт", "астронавт", "space", "planet", "galaxy", "astronaut", "nebula"),
    "ocean": ("мор", "океан", "корабл", "парус", "пляж", "побереж", "ocean", "sea", "beach", "sail", "ship", "coast"),
    "city": ("город", "улиц", "небоскр", "мегапол", "city", "street", "skyline", "urban", "skyscraper"),
    "cozy": ("домик", "хижин", "камин", "уют", "кот", "котён", "котен", "cabin", "cottage", "cozy", "cosy", "fireplace", "cat"),
    "forest": ("лес", "дерев", "чащ", "forest", "tree", "woodland", "woods"),
    "mountains": ("гор", "вершин", "скал", "долин", "путешеств", "mountain", "peak", "valley", "hiking", "journey"),
}


def theme_for_text(prompt: str, text: str = "") -> str:
    """Select a supported illustration theme from a Russian or English scene.

    Explicit visual prompts take precedence over narration. The default is an
    atmospheric mountain landscape, so arbitrary scripts also work offline.
    """
    for source in (prompt, text):
        source = source.casefold()
        # A lighthouse is a more specific subject than the sea around it.
        if any(word in source for word in _KEYWORDS["lighthouse"]):
            return "lighthouse"
        scores = {
            theme: sum(1 for word in words if word in source)
            for theme, words in _KEYWORDS.items()
        }
        winner = max(scores, key=scores.get)
        if scores[winner]:
            return winner
    return "mountains"


def _mix(first: tuple, second: tuple, weight: float) -> tuple[int, ...]:
    return tuple(round(a + (b - a) * weight) for a, b in zip(first, second))


class _Scene:
    def __init__(self, size: tuple[int, int], rng: random.Random):
        self.w, self.h = size
        self.unit = min(size)
        self.rng = rng
        self.image = Image.new("RGB", size)
        self.draw = ImageDraw.Draw(self.image)

    def point(self, x: float, y: float) -> tuple[float, float]:
        return x * self.w, y * self.h

    def polygon(self, points: list[tuple[float, float]], color: tuple | str) -> None:
        self.draw.polygon([self.point(x, y) for x, y in points], fill=color)

    def line(self, points: list[tuple[float, float]], color: tuple | str, width: float = 1) -> None:
        self.draw.line([self.point(x, y) for x, y in points], fill=color,
                       width=max(1, round(width * self.unit / 720)))

    def circle(self, x: float, y: float, radius: float, color: tuple | str) -> None:
        px, py = self.point(x, y)
        r = radius * self.unit
        self.draw.ellipse((px - r, py - r, px + r, py + r), fill=color)

    def gradient(self, stops: list[tuple[float, tuple[int, int, int]]]) -> None:
        strip = Image.new("RGB", (1, self.h))
        colors = []
        current = 0
        for row in range(self.h):
            position = row / max(1, self.h - 1)
            while current < len(stops) - 2 and position > stops[current + 1][0]:
                current += 1
            a, color_a = stops[current]
            b, color_b = stops[current + 1]
            colors.append(_mix(color_a, color_b, min(1, max(0, (position - a) / (b - a)))))
        strip.putdata(colors)
        self.image.paste(strip.resize((self.w, self.h)))

    def glow(self, x: float, y: float, radius: float, color: tuple[int, int, int], opacity: int = 100) -> None:
        # Blur a small light layer, then scale it. This remains fast at 4K.
        factor = min(1.0, 520 / max(self.w, self.h))
        width, height = max(1, round(self.w * factor)), max(1, round(self.h * factor))
        layer = Image.new("RGBA", (width, height))
        draw = ImageDraw.Draw(layer)
        r = radius * self.unit * factor
        cx, cy = x * width, y * height
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(*color, opacity))
        layer = layer.filter(ImageFilter.GaussianBlur(max(1, r * 0.65)))
        self.image.paste(layer.resize((self.w, self.h), Image.Resampling.BILINEAR), (0, 0),
                         layer.getchannel("A").resize((self.w, self.h), Image.Resampling.BILINEAR))

    def stars(self, count: int = 170, bottom: float = 0.58) -> None:
        for _ in range(count):
            x, y = self.rng.random(), self.rng.uniform(0.025, bottom)
            brightness = self.rng.randint(110, 235)
            radius = self.rng.choice((0.0007, 0.001, 0.0012, 0.0017))
            self.circle(x, y, radius, (brightness, brightness, min(255, brightness + 18)))
        for _ in range(5):
            x, y = self.rng.uniform(0.08, 0.94), self.rng.uniform(0.08, bottom * 0.8)
            px, py = self.point(x, y)
            r = self.unit * 0.004
            self.draw.line((px - r, py, px + r, py), fill=(172, 207, 233), width=1)
            self.draw.line((px, py - r, px, py + r), fill=(172, 207, 233), width=1)

    def moon(self, x: float = 0.7, y: float = 0.23, radius: float = 0.043) -> None:
        self.glow(x, y, radius * 2.8, (140, 201, 255), 100)
        self.circle(x, y, radius, (243, 237, 214))
        for _ in range(12):
            angle, offset = self.rng.random() * math.tau, self.rng.uniform(0, radius * 0.65)
            dx = math.cos(angle) * offset * self.unit / self.w
            dy = math.sin(angle) * offset * self.unit / self.h
            self.circle(x + dx, y + dy, self.rng.uniform(0.002, 0.006), (221, 224, 209))

    def mountains(self, baseline: float, color: tuple, peak: float = 0.17, count: int = 11) -> list[tuple[float, float]]:
        points = [(index / (count - 1), baseline - self.rng.uniform(0.0, peak)) for index in range(count)]
        self.polygon([(0, 1), *points, (1, 1)], color)
        return points

    def water(self, horizon: float, color: tuple = (17, 46, 70), light_x: float = 0.68) -> None:
        self.polygon([(0, horizon), (1, horizon), (1, 1), (0, 1)], color)
        for index in range(190):
            y = self.rng.uniform(horizon, 1)
            distance = (y - horizon) / (1 - horizon)
            x = self.rng.random()
            length = self.rng.uniform(0.005, 0.045) * (0.2 + distance)
            shine = max(0, 1 - abs(x - light_x) / (0.015 + distance * 0.22))
            tint = _mix(color, (164, 192, 197), 0.11 + shine * self.rng.uniform(0.15, 0.6))
            self.line([(x - length, y), (x + length, y)], tint, 0.8 + distance * 1.5)

    def pine(self, x: float, ground: float, height: float, color: tuple) -> None:
        width = height * self.h / self.w * self.rng.uniform(0.18, 0.24)
        self.line([(x, ground), (x, ground - height)], color, max(1, height * 15))
        for level in range(7):
            fraction = level / 7
            top = ground - height + height * fraction * 0.75
            spread = width * (0.24 + fraction * 0.9)
            self.polygon([(x, top), (x - spread, top + height * 0.29),
                          (x - spread * 0.28, top + height * 0.26),
                          (x, top + height * 0.31),
                          (x + spread, top + height * 0.29)], color)

    def birds(self, count: int, y: float = 0.42) -> None:
        for _ in range(count):
            x, cy = self.rng.uniform(0.16, 0.82), y + self.rng.uniform(-0.07, 0.06)
            size = self.rng.uniform(0.005, 0.014)
            self.line([(x - size, cy), (x - size * 0.45, cy - size * 0.3), (x, cy + size * 0.15),
                       (x + size * 0.45, cy - size * 0.3), (x + size, cy)], (30, 44, 63), 1.2)


def _forest(scene: _Scene, cozy: bool = False) -> None:
    scene.gradient([(0, (12, 20, 43)), (0.46, (47, 84, 106)), (0.73, (75, 132, 135)), (1, (12, 27, 38))])
    scene.glow(0.47, 0.48, 0.32, (73, 201, 181), 110)
    scene.stars(110, 0.47)
    scene.moon(0.68 if cozy else 0.55, 0.20, 0.04)
    for baseline, color, height in [(0.69, (35, 74, 91), 0.12), (0.79, (23, 59, 71), 0.16)]:
        scene.mountains(baseline, color, height)
        for index in range(33):
            scene.pine(index / 32, baseline + 0.04, scene.rng.uniform(0.12, 0.25), color)
    # A winding stream leads the eye into the frame.
    scene.polygon([(0.49, 0.60), (0.54, 0.64), (0.46, 0.71), (0.58, 0.80), (0.59, 0.89), (0.85, 1),
                   (0.24, 1), (0.45, 0.85), (0.40, 0.75), (0.49, 0.67)], (49, 99, 115))
    for index in range(40):
        y = 0.65 + index / 115
        x = 0.49 + math.sin(y * 19) * (y - 0.58) * 0.20
        length = (y - 0.59) * scene.rng.uniform(0.02, 0.22)
        scene.line([(x - length, y), (x + length, y)], (96, 146, 151), 1.2)
    scene.glow(0.5, 0.63, 0.22, (128, 189, 177), 45)
    if cozy:
        _cabin(scene)
    for x in [0.02, 0.10, 0.19, 0.87, 0.96, 1.04]:
        scene.pine(x, 1.07, scene.rng.uniform(0.44, 0.75), (8, 27, 37))
    for _ in range(38):
        x, y = scene.rng.uniform(0.22, 0.81), scene.rng.uniform(0.62, 0.97)
        if scene.rng.random() > 0.8:
            scene.glow(x, y, 0.009, (175, 240, 118), 95)
        scene.circle(x, y, 0.0015, (176, 210, 126))


def _cabin(scene: _Scene) -> None:
    # A warm cabin remains readable in landscape and vertical compositions.
    x, y = 0.56, 0.73
    span = min(0.22, 0.19 * scene.h / scene.w)
    scene.glow(x, y, 0.12, (255, 169, 68), 115)
    scene.polygon([(x - span, y - 0.08), (x + span, y - 0.08), (x + span, y + 0.11), (x - span, y + 0.11)], (48, 43, 41))
    for offset in range(8):
        cy = y - 0.06 + offset * 0.021
        scene.line([(x - span, cy), (x + span, cy)], (69, 57, 47), 2)
    scene.polygon([(x - span * 1.16, y - 0.065), (x, y - 0.22), (x + span * 1.16, y - 0.065)], (19, 30, 39))
    scene.line([(x - span * 1.16, y - 0.065), (x, y - 0.22), (x + span * 1.16, y - 0.065)], (99, 131, 133), 3)
    window = span * 0.33
    for wx in [x - span * 0.56, x + span * 0.56]:
        scene.polygon([(wx - window / 2, y - 0.035), (wx + window / 2, y - 0.035),
                       (wx + window / 2, y + 0.041), (wx - window / 2, y + 0.041)], (254, 185, 82))
        scene.line([(wx, y - 0.035), (wx, y + 0.041)], (82, 64, 48), 2)
        scene.line([(wx - window / 2, y + 0.005), (wx + window / 2, y + 0.005)], (82, 64, 48), 2)
    scene.polygon([(x - window / 2, y + 0.018), (x + window / 2, y + 0.018), (x + window / 2, y + 0.11), (x - window / 2, y + 0.11)], (28, 32, 36))


def _lighthouse(scene: _Scene) -> None:
    scene.gradient([(0, (13, 18, 45)), (0.43, (42, 65, 99)), (0.67, (116, 115, 131)), (1, (16, 40, 61))])
    scene.glow(0.24, 0.47, 0.32, (137, 139, 173), 75)
    scene.stars(190, 0.49)
    scene.moon(0.25, 0.22, 0.047)
    scene.mountains(0.68, (43, 59, 80), 0.08)
    scene.water(0.67, (19, 48, 68), 0.26)
    scene.polygon([(0.43, 1), (0.55, 0.84), (0.64, 0.79), (0.79, 0.73), (0.90, 0.80), (1, 0.76), (1, 1)], (15, 29, 40))
    scene.polygon([(0.55, 0.84), (0.64, 0.79), (0.79, 0.73), (0.90, 0.80), (0.77, 0.80), (0.66, 0.82)], (43, 59, 64))
    x, top, base = 0.76, 0.42, 0.78
    half = min(0.056, 0.046 * scene.h / scene.w)
    # The translucent searchlight is composited before the tower.
    light = Image.new("RGBA", scene.image.size)
    draw = ImageDraw.Draw(light)
    draw.polygon([scene.point(x, top), scene.point(0, top - 0.07), scene.point(0, top + 0.15)], fill=(247, 222, 150, 22))
    draw.polygon([scene.point(x, top), scene.point(1, top - 0.04), scene.point(1, top + 0.08)], fill=(247, 222, 150, 27))
    scene.image.paste(light, (0, 0), light)
    scene.polygon([(x - half * 0.65, top + 0.04), (x + half * 0.65, top + 0.04),
                   (x + half, base), (x - half, base)], (209, 207, 185))
    scene.polygon([(x + half * 0.20, top + 0.04), (x + half * 0.65, top + 0.04),
                   (x + half, base), (x + half * 0.34, base)], (129, 151, 154))
    for cy in [0.54, 0.64]:
        fraction = (cy - top - 0.04) / (base - top - 0.04)
        band = half * (0.65 + fraction * 0.35)
        scene.polygon([(x - band, cy), (x + band, cy), (x + band * 1.06, cy + 0.035), (x - band * 1.06, cy + 0.035)], (145, 65, 62))
    scene.polygon([(x - half * 0.95, top - 0.024), (x + half * 0.95, top - 0.024),
                   (x + half * 0.95, top + 0.046), (x - half * 0.95, top + 0.046)], (20, 33, 42))
    scene.polygon([(x - half * 0.67, top - 0.012), (x + half * 0.67, top - 0.012),
                   (x + half * 0.67, top + 0.031), (x - half * 0.67, top + 0.031)], (255, 216, 120))
    scene.polygon([(x - half * 1.15, top - 0.025), (x, top - 0.069), (x + half * 1.15, top - 0.025)], (22, 33, 45))
    scene.glow(x, top + 0.007, 0.05, (255, 205, 103), 140)
    scene.circle(x, top + 0.005, 0.005, (255, 242, 193))
    scene.birds(5, 0.49)


def _space(scene: _Scene) -> None:
    scene.gradient([(0, (9, 10, 33)), (0.49, (30, 22, 61)), (0.82, (47, 43, 75)), (1, (13, 20, 35))])
    for x, y, radius, color in [(0.28, 0.35, 0.35, (98, 47, 175)), (0.62, 0.22, 0.25, (31, 103, 147)), (0.75, 0.65, 0.25, (179, 67, 108))]:
        scene.glow(x, y, radius, color, 105)
    scene.stars(400, 0.84)
    # A shaded planet and its ring, using aspect-correct image coordinates.
    x, y, radius = 0.64, 0.33, 0.16
    scene.glow(x, y, radius * 1.18, (139, 148, 250), 100)
    planet_size = max(8, round(radius * scene.unit * 2))
    planet = Image.new("RGBA", (planet_size, planet_size))
    planet_draw = ImageDraw.Draw(planet)
    for row in range(planet_size):
        ratio = row / max(1, planet_size - 1)
        tone = _mix((245, 201, 181), (101, 83, 167), ratio)
        tone = _mix(tone, (231, 178, 156), (math.sin(ratio * 41) + 1) * 0.07)
        planet_draw.line((0, row, planet_size, row), fill=(*tone, 255))
    mask = Image.new("L", planet.size)
    ImageDraw.Draw(mask).ellipse((0, 0, planet_size - 1, planet_size - 1), fill=255)
    px, py = scene.point(x, y)
    scene.image.paste(planet, (round(px - planet_size / 2), round(py - planet_size / 2)), mask)
    ring = Image.new("RGBA", scene.image.size)
    ring_draw = ImageDraw.Draw(ring)
    r = radius * scene.unit
    for offset in range(12):
        spread = r * (1.40 + offset * 0.029)
        ring_draw.arc((px - spread, py - r * 0.33, px + spread, py + r * 0.33), 0, 178,
                      fill=(217, 204, 239, 110 - offset * 5), width=max(1, round(scene.unit / 540)))
    scene.image.paste(ring, (0, 0), ring)
    scene.circle(0.21, 0.49, 0.037, (150, 184, 204))
    scene.circle(0.20, 0.48, 0.035, (25, 42, 67))
    scene.mountains(0.86, (35, 39, 67), 0.14)
    scene.mountains(1.02, (13, 23, 41), 0.22)
    # A tiny observer gives the cosmic landscape scale.
    scene.circle(0.43, 0.83, 0.009, (16, 25, 41))
    scene.line([(0.43, 0.84), (0.43, 0.884)], (16, 25, 41), 8)
    scene.line([(0.43, 0.872), (0.422, 0.899)], (16, 25, 41), 3)
    scene.line([(0.43, 0.872), (0.44, 0.9)], (16, 25, 41), 3)


def _city(scene: _Scene) -> None:
    scene.gradient([(0, (16, 17, 44)), (0.41, (70, 46, 89)), (0.66, (218, 122, 117)), (1, (25, 37, 63))])
    scene.glow(0.62, 0.58, 0.24, (255, 171, 114), 130)
    scene.stars(90, 0.37)
    scene.circle(0.66, 0.49, 0.079, (240, 166, 130))
    for depth, baseline, color in [(0, 0.72, (89, 65, 100)), (1, 0.80, (48, 45, 77)), (2, 0.91, (21, 32, 52))]:
        x = -0.02
        while x < 1:
            width = scene.rng.uniform(0.026, 0.081)
            height = scene.rng.uniform(0.09, 0.28) + depth * 0.025
            roof = baseline - height
            scene.polygon([(x, baseline), (x, roof), (x + width, roof), (x + width, baseline)], color)
            if scene.rng.random() < 0.35:
                scene.line([(x + width / 2, roof), (x + width / 2, roof - 0.045)], color, 2)
            if depth:
                for wy in range(max(0, round(height / 0.019) - 1)):
                    for wx in range(max(1, round(width / 0.012))):
                        if scene.rng.random() > 0.54:
                            left = x + 0.005 + wx * 0.012
                            top = roof + 0.012 + wy * 0.019
                            tint = scene.rng.choice([(219, 171, 116), (107, 154, 182), (184, 133, 145)])
                            scene.polygon([(left, top), (left + 0.003, top), (left + 0.003, top + 0.006), (left, top + 0.006)], tint)
            x += width + scene.rng.uniform(0.003, 0.013)
    scene.polygon([(0, 0.91), (1, 0.91), (1, 1), (0, 1)], (18, 30, 48))
    for _ in range(80):
        x, y = scene.rng.random(), scene.rng.uniform(0.92, 0.995)
        scene.line([(x, y), (x + scene.rng.uniform(0.003, 0.025), y)], scene.rng.choice([(73, 93, 117), (112, 76, 103), (160, 123, 100)]), 1.5)
    scene.line([(0, 0.913), (1, 0.913)], (208, 143, 118), 1.8)


def _ocean(scene: _Scene) -> None:
    scene.gradient([(0, (34, 54, 87)), (0.38, (137, 125, 153)), (0.64, (247, 180, 139)), (1, (27, 65, 84))])
    scene.glow(0.58, 0.55, 0.23, (255, 195, 136), 160)
    scene.circle(0.58, 0.54, 0.071, (255, 220, 159))
    scene.mountains(0.68, (69, 91, 112), 0.07)
    scene.water(0.68, (30, 78, 103), 0.58)
    # Simple linen sails, with enough contrast to read behind animation.
    x, y = 0.44, 0.79
    spread = min(0.10, 0.12 * scene.h / scene.w)
    scene.polygon([(x - spread * 0.8, y), (x + spread, y), (x + spread * 0.60, y + 0.03), (x - spread * 0.56, y + 0.03)], (19, 41, 55))
    scene.line([(x, y), (x, y - 0.21)], (26, 45, 57), 2.4)
    scene.polygon([(x - 0.004, y - 0.21), (x - spread * 0.80, y - 0.015), (x - 0.004, y - 0.015)], (242, 218, 178))
    scene.polygon([(x + 0.004, y - 0.17), (x + spread * 0.88, y - 0.025), (x + 0.004, y - 0.025)], (194, 185, 169))
    scene.birds(8, 0.39)
    scene.polygon([(0, 0.96), (0.10, 0.91), (0.17, 0.94), (0.28, 1), (0, 1)], (15, 39, 53))


def _mountains(scene: _Scene) -> None:
    scene.gradient([(0, (15, 29, 59)), (0.39, (88, 104, 134)), (0.65, (222, 169, 142)), (1, (19, 44, 61))])
    scene.stars(90, 0.28)
    scene.glow(0.63, 0.50, 0.25, (255, 180, 134), 110)
    scene.circle(0.63, 0.47, 0.048, (250, 211, 168))
    scene.mountains(0.66, (112, 114, 138), 0.23)
    # Large faceted, snow-capped peaks.
    for x, y, spread in [(0.22, 0.30, 0.37), (0.64, 0.25, 0.38), (0.97, 0.39, 0.29)]:
        y += scene.rng.uniform(-0.035, 0.035)
        scene.polygon([(x - spread, 0.84), (x, y), (x + spread, 0.84)], (54, 76, 101))
        scene.polygon([(x, y), (x + spread * 0.17, 0.63), (x + spread, 0.84)], (39, 60, 84))
        scene.polygon([(x - spread * 0.24, y + (0.84 - y) * 0.24), (x, y),
                       (x + spread * 0.26, y + (0.84 - y) * 0.26), (x + spread * 0.075, y + 0.09),
                       (x + spread * 0.03, y + 0.15), (x - spread * 0.06, y + 0.11),
                       (x - spread * 0.16, y + 0.15)], (198, 206, 205))
    scene.water(0.79, (24, 57, 74), 0.63)
    scene.polygon([(0, 0.80), (0.16, 0.84), (0.31, 0.87), (0.39, 1), (0, 1)], (14, 35, 46))
    scene.polygon([(1, 0.76), (0.90, 0.84), (0.79, 0.89), (0.73, 1), (1, 1)], (14, 35, 46))
    for x in [0.03, 0.10, 0.20, 0.89, 0.98]:
        scene.pine(x, 1.04, scene.rng.uniform(0.19, 0.38), (10, 29, 39))


def _vignette(image: Image.Image) -> Image.Image:
    width, height = 192, 192
    mask = Image.new("RGB", (width, height))
    values = []
    for y in range(height):
        for x in range(width):
            distance = ((x / (width - 1) - 0.5) ** 2 + (y / (height - 1) - 0.46) ** 2) / 0.5
            value = round(255 - 64 * min(1, distance) ** 1.5)
            values.append((value, value, value))
    mask.putdata(values)
    return ImageChops.multiply(image, mask.resize(image.size, Image.Resampling.BILINEAR))


def render_illustration(
    prompt: str,
    text: str,
    output: Path,
    size: tuple[int, int] = (1280, 720),
    seed: int = 0,
) -> Path:
    """Write a deterministic RGB PNG for an offline video scene.

    Portrait, square, landscape, and 4K sizes are supported. The image is drawn
    at the requested resolution. No network, credentials, fonts, or AI service
    is needed. The caller can animate the result with pan/zoom and add captions.
    """
    if (len(size) != 2 or any(not isinstance(value, int) or isinstance(value, bool) for value in size)
            or any(value < 1 or value > 8192 for value in size)):
        raise ValueError("Image dimensions must be integers from 1 to 8192")
    digest = hashlib.sha256(f"{seed}\0{prompt}\0{text}".encode("utf-8")).digest()
    scene = _Scene(size, random.Random(int.from_bytes(digest[:16], "big")))
    theme = theme_for_text(prompt, text)
    painters = {"forest": _forest, "cozy": lambda canvas: _forest(canvas, cozy=True),
                "lighthouse": _lighthouse, "space": _space, "city": _city,
                "ocean": _ocean, "mountains": _mountains}
    painters[theme](scene)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    _vignette(scene.image).save(output, format="PNG", optimize=False)
    return output

from __future__ import annotations

import asyncio
import functools
import hashlib
import io
import logging
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import aiohttp
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

logger = logging.getLogger(__name__)

# Visual theme palette per rarity
RARITY_THEMES: Dict[str, Dict[str, Tuple[int, int, int]]] = {
    "common": {
        "border": (160, 174, 192),
        "glow": (113, 128, 150),
        "bg_top": (38, 45, 58),
        "bg_bot": (18, 22, 30),
        "badge": (92, 107, 128),
    },
    "rare": {
        "border": (66, 153, 225),
        "glow": (49, 130, 206),
        "bg_top": (20, 48, 86),
        "bg_bot": (12, 22, 42),
        "badge": (43, 108, 176),
    },
    "epic": {
        "border": (183, 148, 244),
        "glow": (128, 90, 213),
        "bg_top": (56, 26, 86),
        "bg_bot": (22, 12, 38),
        "badge": (107, 70, 193),
    },
    "legendary": {
        "border": (246, 201, 74),
        "glow": (214, 158, 46),
        "bg_top": (78, 52, 14),
        "bg_bot": (28, 18, 8),
        "badge": (183, 121, 31),
    },
    "mythic": {
        "border": (255, 92, 122),
        "glow": (229, 62, 62),
        "bg_top": (86, 16, 40),
        "bg_bot": (26, 8, 22),
        "badge": (197, 48, 48),
    },
}

ELEMENT_COLORS: Dict[str, Tuple[int, int, int]] = {
    "fire": (245, 101, 101),
    "water": (66, 153, 225),
    "wind": (72, 187, 120),
    "earth": (214, 158, 46),
    "light": (250, 240, 137),
    "dark": (159, 122, 234),
}

STAR_ACCENT_COLORS: Dict[int, Tuple[int, int, int]] = {
    1: (203, 213, 224),
    2: (144, 205, 244),
    3: (214, 188, 250),
    4: (250, 204, 21),
    5: (255, 107, 129),
}


@functools.lru_cache(maxsize=64)
def _load_font_cached(size: int, bold: bool, fonts_dir_str: str) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates: List[str] = []
    if fonts_dir_str:
        fd = Path(fonts_dir_str)
        if fd.exists():
            for name in (
                "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",
                "NotoSans-Bold.ttf" if bold else "NotoSans-Regular.ttf",
                "Inter-Bold.ttf" if bold else "Inter-Regular.ttf",
            ):
                p = fd / name
                if p.exists():
                    candidates.append(str(p))

    candidates.extend(
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf" if bold else "/System/Library/Fonts/Supplemental/Arial.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ]
    )
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _load_font(size: int, bold: bool = False, fonts_dir: Optional[Path] = None) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return _load_font_cached(size, bold, str(fonts_dir) if fonts_dir else "")


@functools.lru_cache(maxsize=32)
def _make_gradient_cached(size: Tuple[int, int], top: Tuple[int, int, int], bottom: Tuple[int, int, int]) -> Image.Image:
    w, h = size
    # Build 1xH vertical gradient and resize (orders of magnitude faster than drawing h lines)
    strip = Image.new("RGB", (1, h))
    pixels = []
    denom = max(1, h - 1)
    for y in range(h):
        ratio = y / denom
        pixels.append((
            int(top[0] + (bottom[0] - top[0]) * ratio),
            int(top[1] + (bottom[1] - top[1]) * ratio),
            int(top[2] + (bottom[2] - top[2]) * ratio),
        ))
    strip.putdata(pixels)
    return strip.resize((w, h), Image.Resampling.NEAREST).convert("RGBA")


def _make_gradient(size: Tuple[int, int], top: Tuple[int, int, int], bottom: Tuple[int, int, int]) -> Image.Image:
    return _make_gradient_cached(size, top, bottom).copy()


def _draw_star_shape(draw: ImageDraw.ImageDraw, cx: float, cy: float, outer_r: float, fill: Tuple[int, int, int], outline: Tuple[int, int, int]) -> None:
    import math

    inner_r = outer_r * 0.46
    points: List[Tuple[float, float]] = []
    for i in range(10):
        angle = math.radians(-90 + i * 36)
        r = outer_r if i % 2 == 0 else inner_r
        points.append((cx + math.cos(angle) * r, cy + math.sin(angle) * r))
    draw.polygon(points, fill=fill, outline=outline)


def _rounded_image(img: Image.Image, size: Tuple[int, int], radius: int) -> Image.Image:
    fitted = ImageOps.fit(img.convert("RGBA"), size, method=Image.Resampling.BILINEAR, centering=(0.5, 0.25))
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size[0], size[1]], radius=radius, fill=255)
    result = Image.new("RGBA", size, (0, 0, 0, 0))
    result.paste(fitted, (0, 0), mask)
    return result


def _truncate_px(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> str:
    text = str(text or "")
    if draw.textlength(text, font=font) <= max_width:
        return text
    while len(text) > 1 and draw.textlength(text + "…", font=font) > max_width:
        text = text[:-1]
    return text + "…"


class CardRenderer:
    """Pillow-based renderer for anime RPG cards and turn-based Arena battle screens."""

    def __init__(self, cache_dir: Path, fonts_dir: Optional[Path] = None) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.fonts_dir = fonts_dir
        self._http: Optional[aiohttp.ClientSession] = None
        self._art_cache: "OrderedDict[str, Image.Image]" = OrderedDict()

    def _put_art_cache(self, key: str, img: Image.Image) -> None:
        self._art_cache[key] = img
        self._art_cache.move_to_end(key)
        while len(self._art_cache) > 64:
            self._art_cache.popitem(last=False)

    def _get_art_cache(self, key: str) -> Optional[Image.Image]:
        img = self._art_cache.get(key)
        if img is not None:
            self._art_cache.move_to_end(key)
        return img

    async def close(self) -> None:
        if self._http is not None and not self._http.closed:
            await self._http.close()

    async def _get_http(self) -> aiohttp.ClientSession:
        if self._http is None or self._http.closed:
            self._http = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=12),
                headers={"User-Agent": "AnimeCardRPGBot/1.0"},
            )
        return self._http

    async def _load_artwork(self, card: Dict[str, Any]) -> Image.Image:
        local_path = card.get("image_local")
        if local_path:
            cached_mem = self._get_art_cache(str(local_path))
            if cached_mem is not None:
                return cached_mem
            p = Path(local_path)
            if p.exists() and p.is_file():
                try:
                    img = Image.open(p).convert("RGBA")
                    self._put_art_cache(str(local_path), img)
                    return img
                except OSError as exc:
                    logger.warning("Failed to open local image %s: %s", p, exc)

        image_url = card.get("image_url")
        if image_url:
            cached_mem = self._get_art_cache(image_url)
            if cached_mem is not None:
                return cached_mem
            digest = hashlib.sha1(image_url.encode("utf-8")).hexdigest()
            cached_file = self.cache_dir / f"{digest}.jpg"
            if cached_file.exists():
                try:
                    img = Image.open(cached_file).convert("RGBA")
                    self._put_art_cache(image_url, img)
                    return img
                except OSError:
                    cached_file.unlink(missing_ok=True)
            try:
                session = await self._get_http()
                async with session.get(image_url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                    if resp.status == 200:
                        raw = await resp.read()
                        img = Image.open(io.BytesIO(raw)).convert("RGB")
                        img.save(cached_file, format="JPEG", quality=85)
                        rgba = img.convert("RGBA")
                        self._put_art_cache(image_url, rgba)
                        return rgba
            except Exception as exc:
                logger.warning("Could not fetch card artwork %s: %s", image_url, exc)

        return self._generate_placeholder_art(
            name=str(card.get("name", "?")),
            rarity=str(card.get("rarity", "common")),
            element=str(card.get("element", "fire")),
        )

    def _generate_placeholder_art(self, name: str, rarity: str, element: str) -> Image.Image:
        theme = RARITY_THEMES.get(rarity, RARITY_THEMES["common"])
        el_color = ELEMENT_COLORS.get(element, (180, 180, 200))
        img = _make_gradient((500, 560), theme["bg_top"], el_color)
        draw = ImageDraw.Draw(img)
        draw.ellipse([100, 130, 400, 430], fill=(255, 255, 255, 28), outline=(255, 255, 255, 90), width=4)
        initials = "".join(part[0] for part in name.split()[:2]).upper() or "AN"
        font = _load_font(120, bold=True, fonts_dir=self.fonts_dir)
        bbox = draw.textbbox((0, 0), initials, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(((500 - tw) / 2, (560 - th) / 2 - 20), initials, fill=(255, 255, 255, 235), font=font)
        return img

    def _render_card_sync(
        self,
        art: Image.Image,
        card: Dict[str, Any],
        rarity_label: str,
        element_label: str,
        class_label: str,
    ) -> bytes:
        w, h = 640, 920
        rarity = str(card.get("rarity", "common")).lower()
        element = str(card.get("element", "fire")).lower()
        stars = max(1, min(5, int(card.get("stars", 1))))
        theme = RARITY_THEMES.get(rarity, RARITY_THEMES["common"])
        el_color = ELEMENT_COLORS.get(element, (200, 200, 200))
        star_frame = STAR_ACCENT_COLORS.get(stars, theme["border"])

        canvas = _make_gradient((w, h), theme["bg_top"], theme["bg_bot"])

        # Subtle radial element aura behind portrait + diagonal foil sheen for Epic+
        fx = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        fdraw = ImageDraw.Draw(fx)
        fdraw.ellipse([70, 90, w - 70, 580], fill=el_color + (42,))
        if rarity in ("epic", "legendary", "mythic") or stars >= 4:
            sheen_alpha = 32 if rarity == "mythic" else (24 if rarity == "legendary" else 16)
            for offset in (-120, 120, 340):
                fdraw.polygon(
                    [(offset, 0), (offset + 90, 0), (offset - 260, h), (offset - 350, h)],
                    fill=(255, 255, 255, sheen_alpha),
                )
        canvas = Image.alpha_composite(canvas, fx)

        # Outer aura glow for higher rarities or stars >= 3
        glow_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(glow_layer)
        glow_width = 18 if (rarity in ("legendary", "mythic") or stars >= 4) else 10
        gdraw.rounded_rectangle([16, 16, w - 16, h - 16], radius=36, outline=theme["glow"] + (195,), width=glow_width)
        glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(9))
        canvas = Image.alpha_composite(canvas, glow_layer)

        draw = ImageDraw.Draw(canvas)

        # Metallic bevel triple-border frame (outer rarity, dark mat, inner star accent)
        draw.rounded_rectangle([16, 16, w - 16, h - 16], radius=36, outline=theme["border"], width=8)
        draw.rounded_rectangle([26, 26, w - 26, h - 26], radius=28, outline=(10, 12, 20), width=4)
        draw.rounded_rectangle([31, 31, w - 31, h - 31], radius=25, outline=star_frame, width=3)

        # Diamond corner ornaments for 3+ stars
        if stars >= 3:
            for cx, cy in ((34, 34), (w - 34, 34), (34, h - 34), (w - 34, h - 34)):
                draw.polygon([(cx, cy - 10), (cx + 10, cy), (cx, cy + 10), (cx - 10, cy)], fill=star_frame, outline=(255, 255, 255))

        f_badge = _load_font(21, bold=True, fonts_dir=self.fonts_dir)
        f_title = _load_font(35, bold=True, fonts_dir=self.fonts_dir)
        f_sub = _load_font(21, bold=False, fonts_dir=self.fonts_dir)
        f_stat_lbl = _load_font(17, bold=True, fonts_dir=self.fonts_dir)
        f_stat_val = _load_font(28, bold=True, fonts_dir=self.fonts_dir)

        # Top rarity pill (with shadow)
        rarity_text = rarity_label.upper()
        r_w = int(draw.textlength(rarity_text, font=f_badge)) + 40
        draw.rounded_rectangle([52, 51, 52 + r_w, 95], radius=16, fill=(0, 0, 0, 130))
        draw.rounded_rectangle([50, 48, 50 + r_w, 92], radius=16, fill=theme["badge"], outline=theme["border"], width=2)
        draw.text((70, 58), rarity_text, fill=(255, 255, 255), font=f_badge)

        # Top-right element pill (with shadow)
        el_text = element_label.upper()
        e_w = int(draw.textlength(el_text, font=f_badge)) + 40
        draw.rounded_rectangle([w - 48 - e_w, 51, w - 48, 95], radius=16, fill=(0, 0, 0, 130))
        draw.rounded_rectangle([w - 50 - e_w, 48, w - 50, 92], radius=16, fill=el_color, outline=(255, 255, 255), width=2)
        el_txt_color = (20, 20, 25) if element == "light" else (255, 255, 255)
        draw.text((w - 50 - e_w + 20, 58), el_text, fill=el_txt_color, font=f_badge)

        # Artwork frame with drop shadow + soft bottom fade
        art_box = (52, 108, w - 52, 558)
        art_w = art_box[2] - art_box[0]
        art_h = art_box[3] - art_box[1]
        draw.rounded_rectangle([art_box[0] + 4, art_box[1] + 5, art_box[2] + 4, art_box[3] + 5], radius=24, fill=(0, 0, 0, 140))
        rounded_art = _rounded_image(art, (art_w, art_h), radius=22)

        # Bottom vignette overlay on portrait
        vig = Image.new("RGBA", (art_w, art_h), (0, 0, 0, 0))
        vdraw = ImageDraw.Draw(vig)
        for y in range(int(art_h * 0.72), art_h):
            t = (y - art_h * 0.72) / max(1, art_h * 0.28)
            vdraw.line([(0, y), (art_w, y)], fill=(8, 10, 18, int(185 * t)))
        v_mask = Image.new("L", (art_w, art_h), 0)
        ImageDraw.Draw(v_mask).rounded_rectangle([0, 0, art_w, art_h], radius=22, fill=255)
        rounded_art.alpha_composite(vig)
        art_comp = Image.new("RGBA", (art_w, art_h), (0, 0, 0, 0))
        art_comp.paste(rounded_art, (0, 0), v_mask)

        canvas.alpha_composite(art_comp, (art_box[0], art_box[1]))
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle(art_box, radius=22, outline=star_frame, width=4)

        # Class ribbon over bottom-left of art + star count pill on bottom-right
        cls_text = class_label.upper()
        c_w = int(draw.textlength(cls_text, font=f_stat_lbl)) + 28
        draw.rounded_rectangle([art_box[0] + 14, art_box[3] - 46, art_box[0] + 14 + c_w, art_box[3] - 12], radius=10, fill=(12, 16, 28, 225), outline=theme["border"], width=2)
        draw.text((art_box[0] + 28, art_box[3] - 39), cls_text, fill=(245, 245, 255), font=f_stat_lbl)

        tier_text = f"{stars}★"
        t_w = int(draw.textlength(tier_text, font=f_stat_lbl)) + 24
        draw.rounded_rectangle([art_box[2] - 14 - t_w, art_box[3] - 46, art_box[2] - 14, art_box[3] - 12], radius=10, fill=(12, 16, 28, 225), outline=star_frame, width=2)
        draw.text((art_box[2] - 14 - t_w + 12, art_box[3] - 39), tier_text, fill=(255, 220, 90), font=f_stat_lbl)

        # Stars strip centered below art with subtle shadow
        star_spacing = 46
        start_x = w / 2 - ((stars - 1) * star_spacing) / 2
        for i in range(stars):
            sx = start_x + i * star_spacing
            _draw_star_shape(draw, sx + 2, 595, outer_r=19, fill=(0, 0, 0), outline=(0, 0, 0))
            _draw_star_shape(draw, sx, 592, outer_r=19, fill=(255, 215, 64), outline=(140, 82, 0))

        # Character name (with drop shadow) & anime title
        name = _truncate_px(draw, str(card.get("name", "Unknown")), f_title, w - 104)
        nw = draw.textlength(name, font=f_title)
        draw.text(((w - nw) / 2 + 2, 626), name, fill=(0, 0, 0), font=f_title)
        draw.text(((w - nw) / 2, 624), name, fill=(255, 255, 255), font=f_title)

        anime = _truncate_px(draw, str(card.get("anime_title", "Anime")), f_sub, w - 110)
        aw = draw.textlength(anime, font=f_sub)
        draw.text(((w - aw) / 2, 668), anime, fill=(203, 213, 224), font=f_sub)

        # Accent divider line
        draw.line([(96, 700), (w - 96, 700)], fill=theme["border"], width=2)
        draw.ellipse([w // 2 - 4, 696, w // 2 + 4, 704], fill=star_frame)

        # Stats 2x2 grid with sleek left accent bar
        stats = [
            ("HP", int(card.get("hp", card.get("base_hp", 0))), (245, 101, 101)),
            ("ATK", int(card.get("atk", card.get("base_atk", 0))), (246, 173, 85)),
            ("DEF", int(card.get("def", card.get("base_def", 0))), (99, 179, 237)),
            ("SPD", int(card.get("spd", card.get("base_spd", 0))), (104, 211, 145)),
        ]
        box_w, box_h = 262, 64
        positions = [(54, 714), (324, 714), (54, 788), (324, 788)]
        for (lbl, val, accent), (bx, by) in zip(stats, positions):
            draw.rounded_rectangle([bx, by, bx + box_w, by + box_h], radius=14, fill=(14, 18, 30, 235), outline=(accent[0] // 2 + 40, accent[1] // 2 + 40, accent[2] // 2 + 40), width=2)
            draw.rounded_rectangle([bx + 8, by + 12, bx + 15, by + box_h - 12], radius=3, fill=accent)
            draw.text((bx + 26, by + 21), lbl, fill=accent, font=f_stat_lbl)
            val_str = str(val)
            vw = draw.textlength(val_str, font=f_stat_val)
            draw.text((bx + box_w - vw - 18, by + 15), val_str, fill=(255, 255, 255), font=f_stat_val)

        # Power footer bar
        power = int(card.get("power", card.get("base_power", 0)))
        draw.rounded_rectangle([54, 862, w - 54, 898], radius=12, fill=theme["badge"], outline=star_frame, width=2)
        p_text = f"⚡ POWER: {power}"
        pw = draw.textlength(p_text, font=f_badge)
        draw.text(((w - pw) / 2, 868), p_text, fill=(255, 255, 255), font=f_badge)

        out = io.BytesIO()
        canvas.convert("RGB").save(out, format="PNG", compress_level=1)
        return out.getvalue()

    async def render_card(
        self,
        card: Dict[str, Any],
        rarity_label: str,
        element_label: str,
        class_label: str,
    ) -> bytes:
        art = await self._load_artwork(card)
        return await asyncio.to_thread(self._render_card_sync, art, card, rarity_label, element_label, class_label)

    def _render_battle_sync(
        self,
        art1: Image.Image,
        art2: Image.Image,
        *,
        mode_label: str,
        turn: int,
        p1_name: str,
        p2_name: str,
        f1: Dict[str, Any],
        f2: Dict[str, Any],
        p1_alive: List[bool],
        p2_alive: List[bool],
        active_side: int,
        banner_text: str,
    ) -> bytes:
        w, h = 1100, 620
        canvas = _make_gradient((w, h), (18, 24, 46), (10, 12, 24))
        draw = ImageDraw.Draw(canvas)

        # Subtle arena floor grid glow
        draw.ellipse([180, 440, 920, 640], fill=(79, 70, 229, 32), outline=(129, 140, 248, 80), width=2)

        f_header = _load_font(26, bold=True, fonts_dir=self.fonts_dir)
        f_name = _load_font(24, bold=True, fonts_dir=self.fonts_dir)
        f_card = _load_font(22, bold=True, fonts_dir=self.fonts_dir)
        f_small = _load_font(18, bold=True, fonts_dir=self.fonts_dir)
        f_vs = _load_font(52, bold=True, fonts_dir=self.fonts_dir)
        f_banner = _load_font(20, bold=False, fonts_dir=self.fonts_dir)

        # Header bar
        draw.rounded_rectangle([24, 16, w - 24, 68], radius=14, fill=(24, 32, 60), outline=(99, 102, 241), width=2)
        h_text = f"{mode_label.upper()}  •  TURN {turn}"
        hw = draw.textlength(h_text, font=f_header)
        draw.text(((w - hw) / 2, 26), h_text, fill=(255, 255, 255), font=f_header)

        def draw_fighter(
            x: int,
            art: Image.Image,
            owner: str,
            fighter: Dict[str, Any],
            alive_list: List[bool],
            is_active: bool,
            align_right: bool = False,
        ) -> None:
            panel_w = 420
            rarity = str(fighter.get("rarity", "common"))
            theme = RARITY_THEMES.get(rarity, RARITY_THEMES["common"])
            border_color = (250, 204, 21) if is_active else theme["border"]
            draw.rounded_rectangle([x, 86, x + panel_w, 530], radius=22, fill=(20, 26, 44, 235), outline=border_color, width=5 if is_active else 3)

            # Owner name + alive dots
            oname = _truncate_px(draw, owner, f_name, 260)
            draw.text((x + 20, 100), oname, fill=(255, 255, 255), font=f_name)
            for i, alive in enumerate(alive_list):
                dx = x + panel_w - 30 - (len(alive_list) - 1 - i) * 26
                dot_color = (72, 187, 120) if alive else (245, 101, 101)
                draw.ellipse([dx - 9, 106, dx + 9, 124], fill=dot_color, outline=(255, 255, 255), width=2)

            # Fighter art
            art_w, art_h = 376, 265
            rounded = _rounded_image(art, (art_w, art_h), radius=16)
            canvas.alpha_composite(rounded, (x + 22, 142))
            draw_local = ImageDraw.Draw(canvas)
            draw_local.rounded_rectangle([x + 22, 142, x + 22 + art_w, 142 + art_h], radius=16, outline=theme["border"], width=3)

            # Defending shield overlay badge
            if fighter.get("defending"):
                draw_local.rounded_rectangle([x + 34, 154, x + 150, 186], radius=8, fill=(49, 130, 206, 230), outline=(255, 255, 255), width=2)
                draw_local.text((x + 48, 160), "GUARD", fill=(255, 255, 255), font=f_small)

            # Stars badge over bottom-right of art
            stars = max(1, min(5, int(fighter.get("stars", 1))))
            for s in range(stars):
                _draw_star_shape(draw_local, x + panel_w - 40 - s * 26, 386, 10, (255, 215, 64), (120, 72, 0))

            # Card Name
            cname = _truncate_px(draw_local, str(fighter.get("name", "Hero")), f_card, panel_w - 44)
            draw_local.text((x + 22, 418), cname, fill=(255, 255, 255), font=f_card)

            # HP Bar
            cur_hp = max(0, int(fighter.get("hp", 0)))
            max_hp = max(1, int(fighter.get("max_hp", 1)))
            ratio = max(0.0, min(1.0, cur_hp / max_hp))
            hp_color = (72, 187, 120) if ratio > 0.5 else ((236, 201, 75) if ratio > 0.25 else (245, 101, 101))
            bar_x, bar_y, bar_w, bar_h = x + 22, 452, panel_w - 44, 28
            draw_local.rounded_rectangle([bar_x, bar_y, bar_x + bar_w, bar_y + bar_h], radius=10, fill=(38, 44, 62), outline=(140, 150, 175), width=2)
            if ratio > 0:
                fill_w = max(14, int(bar_w * ratio))
                draw_local.rounded_rectangle([bar_x, bar_y, bar_x + fill_w, bar_y + bar_h], radius=10, fill=hp_color)
            hp_txt = f"HP {cur_hp} / {max_hp}"
            tw = draw_local.textlength(hp_txt, font=f_small)
            draw_local.text((bar_x + (bar_w - tw) / 2, bar_y + 4), hp_txt, fill=(255, 255, 255), font=f_small)

            # Quick stats strip
            el_txt = str(fighter.get("element", "")).upper()
            stat_line = f"ATK {fighter.get('atk', 0)}  •  DEF {fighter.get('def', 0)}  •  SPD {fighter.get('spd', 0)}  •  {el_txt}"
            stat_line = _truncate_px(draw_local, stat_line, f_small, panel_w - 44)
            draw_local.text((x + 22, 492), stat_line, fill=(203, 213, 224), font=f_small)

        draw_fighter(34, art1, p1_name, f1, p1_alive, is_active=(active_side == 0))
        draw_fighter(w - 34 - 420, art2, p2_name, f2, p2_alive, is_active=(active_side == 1), align_right=True)

        # Center VS badge
        draw = ImageDraw.Draw(canvas)
        draw.ellipse([w // 2 - 58, 255, w // 2 + 58, 371], fill=(229, 62, 62), outline=(250, 204, 21), width=5)
        vs_w = draw.textlength("VS", font=f_vs)
        draw.text((w / 2 - vs_w / 2, 282), "VS", fill=(255, 255, 255), font=f_vs)

        # Bottom action banner
        draw.rounded_rectangle([24, 548, w - 24, 602], radius=14, fill=(15, 23, 42, 240), outline=(99, 102, 241), width=2)
        b_clean = banner_text.replace("<b>", "").replace("</b>", "").replace("<i>", "").replace("</i>", "")
        b_clean = _truncate_px(draw, b_clean, f_banner, w - 90)
        bw = draw.textlength(b_clean, font=f_banner)
        draw.text(((w - bw) / 2, 563), b_clean, fill=(226, 232, 240), font=f_banner)

        out = io.BytesIO()
        canvas.convert("RGB").save(out, format="PNG", compress_level=1)
        return out.getvalue()

    async def render_battle_screen(
        self,
        *,
        mode_label: str,
        turn: int,
        p1_name: str,
        p2_name: str,
        f1: Dict[str, Any],
        f2: Dict[str, Any],
        p1_alive: List[bool],
        p2_alive: List[bool],
        active_side: int,
        banner_text: str,
    ) -> bytes:
        art1, art2 = await asyncio.gather(self._load_artwork(f1), self._load_artwork(f2))
        return await asyncio.to_thread(
            self._render_battle_sync,
            art1,
            art2,
            mode_label=mode_label,
            turn=turn,
            p1_name=p1_name,
            p2_name=p2_name,
            f1=f1,
            f2=f2,
            p1_alive=p1_alive,
            p2_alive=p2_alive,
            active_side=active_side,
            banner_text=banner_text,
        )

    def _render_battle_result_sync(
        self,
        mvp_art: Image.Image,
        *,
        won: bool,
        mode_label: str,
        p1_name: str,
        p2_name: str,
        p1_dmg: int,
        p2_dmg: int,
        mvp_name: str,
        mvp_dmg: int,
        turns: int,
        coins: int,
        gems: int,
        elo_delta: Optional[int],
    ) -> bytes:
        w, h = 920, 480
        top = (22, 60, 42) if won else (68, 22, 32)
        bot = (10, 20, 18) if won else (20, 10, 16)
        accent = (74, 222, 128) if won else (248, 113, 113)
        canvas = _make_gradient((w, h), top, bot)
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle([18, 18, w - 18, h - 18], radius=28, outline=accent, width=6)

        f_title = _load_font(44, bold=True, fonts_dir=self.fonts_dir)
        f_sub = _load_font(22, bold=True, fonts_dir=self.fonts_dir)
        f_lbl = _load_font(20, bold=False, fonts_dir=self.fonts_dir)
        f_val = _load_font(28, bold=True, fonts_dir=self.fonts_dir)

        headline = "VICTORY" if won else "DEFEAT"
        draw.text((48, 38), headline, fill=accent, font=f_title)
        draw.text((48, 92), f"{mode_label.upper()}  •  {turns} TURNS", fill=(226, 232, 240), font=f_sub)

        # MVP Portrait on right
        mvp_box = (w - 300, 48, w - 48, 350)
        rounded_mvp = _rounded_image(mvp_art, (mvp_box[2] - mvp_box[0], mvp_box[3] - mvp_box[1]), radius=20)
        canvas.alpha_composite(rounded_mvp, (mvp_box[0], mvp_box[1]))
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle(mvp_box, radius=20, outline=(250, 204, 21), width=4)
        draw.rounded_rectangle([mvp_box[0] + 12, mvp_box[1] + 12, mvp_box[0] + 92, mvp_box[1] + 42], radius=8, fill=(234, 179, 8))
        draw.text((mvp_box[0] + 24, mvp_box[1] + 15), "MVP", fill=(15, 20, 30), font=f_sub)
        m_txt = _truncate_px(draw, mvp_name, f_sub, 250)
        draw.text((mvp_box[0], 362), m_txt, fill=(255, 255, 255), font=f_sub)
        draw.text((mvp_box[0], 392), f"DMG: {mvp_dmg}", fill=(250, 204, 21), font=f_lbl)

        # Damage comparison bar
        draw.text((48, 152), f"{p1_name}: {p1_dmg} DMG", fill=(255, 255, 255), font=f_sub)
        draw.text((48, 184), f"{p2_name}: {p2_dmg} DMG", fill=(203, 213, 224), font=f_lbl)
        total = max(1, p1_dmg + p2_dmg)
        bar_w = 520
        p1_w = max(16, int(bar_w * (p1_dmg / total)))
        draw.rounded_rectangle([48, 220, 48 + bar_w, 254], radius=12, fill=(220, 68, 68))
        draw.rounded_rectangle([48, 220, 48 + p1_w, 254], radius=12, fill=(56, 189, 248))

        # Reward boxes
        boxes = [("COINS", f"+{coins}", (250, 204, 21)), ("GEMS", f"+{gems}", (96, 165, 250))]
        if elo_delta is not None:
            sign = f"+{elo_delta}" if elo_delta >= 0 else str(elo_delta)
            boxes.append(("ELO", sign, accent))
        bx = 48
        for lbl, val, col in boxes:
            draw.rounded_rectangle([bx, 294, bx + 162, 396], radius=16, fill=(15, 23, 42, 220), outline=col, width=3)
            draw.text((bx + 18, 308), lbl, fill=col, font=f_lbl)
            draw.text((bx + 18, 342), val, fill=(255, 255, 255), font=f_val)
            bx += 178

        draw.text((48, 418), "ANIME CARD RPG ARENA", fill=(148, 163, 184), font=f_lbl)
        out = io.BytesIO()
        canvas.convert("RGB").save(out, format="PNG", compress_level=1)
        return out.getvalue()

    async def render_battle_result(
        self,
        *,
        won: bool,
        mode_label: str,
        p1_name: str,
        p2_name: str,
        p1_dmg: int,
        p2_dmg: int,
        mvp_card: Dict[str, Any],
        mvp_dmg: int,
        turns: int,
        coins: int,
        gems: int,
        elo_delta: Optional[int] = None,
    ) -> bytes:
        art = await self._load_artwork(mvp_card)
        return await asyncio.to_thread(
            self._render_battle_result_sync,
            art,
            won=won,
            mode_label=mode_label,
            p1_name=p1_name,
            p2_name=p2_name,
            p1_dmg=p1_dmg,
            p2_dmg=p2_dmg,
            mvp_name=str(mvp_card.get("name", "Hero")),
            mvp_dmg=mvp_dmg,
            turns=turns,
            coins=coins,
            gems=gems,
            elo_delta=elo_delta,
        )

    def _render_profile_card_sync(
        self,
        top_card_art: Optional[Image.Image],
        *,
        name: str,
        title: str,
        elo: int,
        tower_floor: int,
        collection_pct: float,
        unique_cards: int,
        coins: int,
        gems: int,
        deck_power: int,
        strongest_name: str,
        frame_color: Tuple[int, int, int],
        frame_glow: Tuple[int, int, int],
        is_vip: bool,
    ) -> bytes:
        w, h = 960, 500
        canvas = _make_gradient((w, h), (22, 26, 48), (10, 12, 24))
        glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(glow).rounded_rectangle([18, 18, w - 18, h - 18], radius=30, outline=frame_glow + (190,), width=14)
        canvas = Image.alpha_composite(canvas, glow.filter(ImageFilter.GaussianBlur(10)))
        draw = ImageDraw.Draw(canvas)
        draw.rounded_rectangle([18, 18, w - 18, h - 18], radius=30, outline=frame_color, width=6)

        f_name = _load_font(36, bold=True, fonts_dir=self.fonts_dir)
        f_title = _load_font(22, bold=True, fonts_dir=self.fonts_dir)
        f_lbl = _load_font(18, bold=True, fonts_dir=self.fonts_dir)
        f_val = _load_font(28, bold=True, fonts_dir=self.fonts_dir)

        # Avatar circle with initials
        draw.ellipse([48, 48, 158, 158], fill=frame_glow, outline=frame_color, width=4)
        initials = "".join(p[0] for p in name.split()[:2]).upper() or "P"
        iw = draw.textlength(initials, font=f_name)
        draw.text((103 - iw / 2, 82), initials, fill=(255, 255, 255), font=f_name)

        # Name, Title & VIP
        pname = _truncate_px(draw, name + ("  [VIP]" if is_vip else ""), f_name, 460)
        draw.text((182, 56), pname, fill=(255, 255, 255), font=f_name)
        t_txt = _truncate_px(draw, title or "Anime Collector", f_title, 440)
        draw.text((182, 108), t_txt, fill=frame_color, font=f_title)

        # Stats grid
        cards_info = [
            ("ARENA ELO", str(elo), (250, 204, 21)),
            ("TOWER BEST", f"F{tower_floor}", (192, 132, 252)),
            ("DECK POWER", str(deck_power), (248, 113, 113)),
            ("COLLECTION", f"{collection_pct:.1f}% ({unique_cards})", (56, 189, 248)),
            ("COINS", str(coins), (251, 191, 36)),
            ("GEMS", str(gems), (96, 165, 250)),
        ]
        for idx, (lbl, val, col) in enumerate(cards_info):
            col_i = idx % 2
            row_i = idx // 2
            bx = 48 + col_i * 282
            by = 192 + row_i * 92
            draw.rounded_rectangle([bx, by, bx + 266, by + 76], radius=14, fill=(15, 23, 42, 220), outline=col, width=2)
            draw.text((bx + 16, by + 10), lbl, fill=col, font=f_lbl)
            draw.text((bx + 16, by + 36), _truncate_px(draw, val, f_val, 236), fill=(255, 255, 255), font=f_val)

        # Strongest card showcase on right
        sbox = (636, 48, 912, 404)
        if top_card_art is not None:
            rounded = _rounded_image(top_card_art, (sbox[2] - sbox[0], sbox[3] - sbox[1]), radius=20)
            canvas.alpha_composite(rounded, (sbox[0], sbox[1]))
            draw = ImageDraw.Draw(canvas)
        else:
            draw.rounded_rectangle(sbox, radius=20, fill=(30, 36, 56))
        draw.rounded_rectangle(sbox, radius=20, outline=frame_color, width=4)
        draw.rounded_rectangle([sbox[0] + 12, sbox[1] + 12, sbox[0] + 150, sbox[1] + 40], radius=8, fill=(15, 23, 42, 220))
        draw.text((sbox[0] + 22, sbox[1] + 16), "TOP CARD", fill=frame_color, font=f_lbl)
        sname = _truncate_px(draw, strongest_name, f_title, 276)
        sw = draw.textlength(sname, font=f_title)
        draw.text((sbox[0] + (276 - sw) / 2, 418), sname, fill=(255, 255, 255), font=f_title)

        out = io.BytesIO()
        canvas.convert("RGB").save(out, format="PNG", compress_level=1)
        return out.getvalue()

    async def render_profile_card(
        self,
        *,
        name: str,
        title: str,
        elo: int,
        tower_floor: int,
        collection_pct: float,
        unique_cards: int,
        coins: int,
        gems: int,
        deck_power: int,
        strongest_card: Optional[Dict[str, Any]],
        frame_color: Tuple[int, int, int],
        frame_glow: Tuple[int, int, int],
        is_vip: bool,
    ) -> bytes:
        art = await self._load_artwork(strongest_card) if strongest_card else None
        sname = str(strongest_card["name"]) if strongest_card else "None"
        return await asyncio.to_thread(
            self._render_profile_card_sync,
            art,
            name=name,
            title=title,
            elo=elo,
            tower_floor=tower_floor,
            collection_pct=collection_pct,
            unique_cards=unique_cards,
            coins=coins,
            gems=gems,
            deck_power=deck_power,
            strongest_name=sname,
            frame_color=frame_color,
            frame_glow=frame_glow,
            is_vip=is_vip,
        )

from __future__ import annotations

import base64
import io
import textwrap
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from PIL import Image, ImageDraw, ImageFont

_ASSETS_DIR = Path(__file__).resolve().parents[1] / "assets"

_SECTION_META: Dict[str, Dict[str, str]] = {
    "games": {
        "nav": "Games",
        "title": "Games",
        "subtitle": "WORDWALL GAMES FOR STUDENTS",
        "grid_title": "WordWall Games",
        "add_btn": "+ Add Game",
        "cta": "Open Game",
    },
    "game": {
        "nav": "Games",
        "title": "Games",
        "subtitle": "WORDWALL GAMES FOR STUDENTS",
        "grid_title": "WordWall Games",
        "add_btn": "+ Add Game",
        "cta": "Open Game",
    },
    "flashcards": {
        "nav": "Flashcards",
        "title": "Flashcards",
        "subtitle": "INTERACTIVE FLASHCARD DECKS FOR STUDENTS",
        "grid_title": "Flashcard Decks",
        "add_btn": "+ Add Deck",
        "cta": "Open Deck",
    },
    "flashcard": {
        "nav": "Flashcards",
        "title": "Flashcards",
        "subtitle": "INTERACTIVE FLASHCARD DECKS FOR STUDENTS",
        "grid_title": "Flashcard Decks",
        "add_btn": "+ Add Deck",
        "cta": "Open Deck",
    },
    "simulations": {
        "nav": "Simulations",
        "title": "Simulations",
        "subtitle": "REAL-LIFE SPEAKING SCENARIOS FOR STUDENTS",
        "grid_title": "Speaking Simulations",
        "add_btn": "+ Add Simulation",
        "cta": "Open Simulation",
    },
    "simulation": {
        "nav": "Simulations",
        "title": "Simulations",
        "subtitle": "REAL-LIFE SPEAKING SCENARIOS FOR STUDENTS",
        "grid_title": "Speaking Simulations",
        "add_btn": "+ Add Simulation",
        "cta": "Open Simulation",
    },
    "news": {
        "nav": "News",
        "title": "News",
        "subtitle": "CURATED ENGLISH ARTICLES FOR STUDENTS",
        "grid_title": "English News",
        "add_btn": "+ Add Article",
        "cta": "Open Article",
    },
    "exams": {
        "nav": "Exams",
        "title": "Exams",
        "subtitle": "TRIMESTRAL CEFR EVALUATIONS",
        "grid_title": "Trimestral Exams",
        "add_btn": "+ New Exam",
        "cta": "Open Exam",
    },
    "exam": {
        "nav": "Exams",
        "title": "Exams",
        "subtitle": "TRIMESTRAL CEFR EVALUATIONS",
        "grid_title": "Trimestral Exams",
        "add_btn": "+ New Exam",
        "cta": "Open Exam",
    },
}

_FALLBACK_SIBLINGS: List[Dict[str, Any]] = [
    {
        "title": "Travel Phrases with travel, get, go on",
        "description": "Interactive WordWall language game.",
        "levels": ["B1", "B2", "C1"],
    },
    {
        "title": "Holiday - Phrasal Verbs",
        "description": "Interactive WordWall language game.",
        "levels": ["B1", "B2"],
    },
    {
        "title": "Animals",
        "description": "Interactive WordWall language game.",
        "levels": ["A2", "A1", "B1"],
    },
    {
        "title": "Gadgets",
        "description": "Interactive WordWall language game.",
        "levels": ["B1", "A1", "A2"],
    },
    {
        "title": "Chores",
        "description": "Interactive WordWall language game.",
        "levels": ["A1", "A2"],
    },
]

_SIDEBAR_ITEMS = [
    "Students",
    "Reports",
    "Flashcards",
    "Simulations",
    "Games",
    "News",
    "CEFR Materials",
    "RAG & Knowledge",
    "Exams",
    "Learning Trails",
    "Taty's Materials",
    "Feedbacks",
    "WhatsApp Config",
]


def _load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "C:/Windows/Fonts/segoeuib.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
            "C:/Windows/Fonts/arial.ttf",
        ]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except Exception:
            continue
    return ImageFont.load_default()


def _paste_circular_avatar(
    base_img: Image.Image, img_path: Path, xy: tuple[int, int], size: int
) -> bool:
    if not img_path.is_file():
        return False
    try:
        src = (
            Image.open(img_path)
            .convert("RGBA")
            .resize((size, size), Image.Resampling.LANCZOS)
        )
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, size - 1, size - 1], fill=255)
        base_img.paste(src, xy, mask)
        return True
    except Exception:
        return False


def _draw_nav_icon(
    draw: ImageDraw.ImageDraw, x: int, y: int, label: str, color: tuple[int, int, int]
) -> None:
    """Desenha ícones vetoriais minimalistas no estilo Lucide da sidebar real."""
    if label == "Games":
        draw.rounded_rectangle(
            [x, y + 3, x + 16, y + 13], radius=4, outline=color, width=2
        )
        draw.line([(x + 4, y + 8), (x + 8, y + 8)], fill=color, width=2)
        draw.line([(x + 6, y + 6), (x + 6, y + 10)], fill=color, width=2)
        draw.ellipse([x + 11, y + 6, x + 13, y + 8], fill=color)
    elif label in ("Flashcards", "CEFR Materials"):
        draw.rounded_rectangle(
            [x + 1, y + 2, x + 14, y + 11], radius=2, outline=color, width=2
        )
        draw.line([(x + 3, y + 14), (x + 15, y + 14)], fill=color, width=2)
    elif label == "Students":
        draw.ellipse([x + 4, y + 1, x + 11, y + 8], outline=color, width=2)
        draw.arc([x + 1, y + 9, x + 14, y + 18], 180, 360, fill=color, width=2)
    else:
        draw.rounded_rectangle(
            [x + 2, y + 2, x + 14, y + 14], radius=3, outline=color, width=2
        )


def _draw_activity_card(
    draw: ImageDraw.ImageDraw,
    *,
    x: int,
    y: int,
    w: int,
    h: int,
    item: Dict[str, Any],
    cta_label: str,
    is_highlighted: bool,
    fonts: Dict[str, ImageFont.ImageFont],
) -> None:
    card_bg = (23, 15, 35)
    card_border = (46, 33, 66)
    pill_bg = (34, 24, 52)
    pill_text = (168, 155, 190)
    green_pub = (34, 197, 94)
    text_white = (244, 242, 250)
    text_muted = (150, 140, 168)
    purple_cta = (176, 118, 226)

    # Fundo do card (idêntico ao GamesSection.vue)
    draw.rounded_rectangle(
        [x, y, x + w, y + h], radius=14, fill=card_bg, outline=card_border, width=1
    )

    # Linha superior: checkbox + níveis CEFR + "Published"
    cb_x, cb_y = x + 18, y + 18
    draw.rounded_rectangle(
        [cb_x, cb_y, cb_x + 14, cb_y + 14], radius=3, outline=(74, 58, 102), width=1
    )

    px = cb_x + 24
    levels = [
        str(lv).strip().upper()
        for lv in (item.get("levels") or ["B1"])
        if str(lv).strip()
    ][:5]
    for lv in levels:
        pw = max(28, len(lv) * 9 + 14)
        draw.rounded_rectangle(
            [px, cb_y - 2, px + pw, cb_y + 18], radius=5, fill=pill_bg
        )
        draw.text((px + 7, cb_y + 1), lv, fill=pill_text, font=fonts["pill"])
        px += pw + 6

    draw.text((x + w - 76, cb_y + 1), "Published", fill=green_pub, font=fonts["pub"])

    # Título em branco negrito
    raw_title = str(item.get("title") or "Activity").strip()
    title_lines = textwrap.wrap(raw_title, width=30)[:2]
    ty = y + 54
    for line in title_lines:
        draw.text((x + 18, ty), line, fill=text_white, font=fonts["card_title"])
        ty += 22

    # Descrição curta
    raw_desc = str(
        item.get("description") or "Interactive WordWall language game."
    ).strip()
    desc_lines = textwrap.wrap(raw_desc, width=42)[:2]
    dy = ty + 6
    for line in desc_lines:
        draw.text((x + 18, dy), line, fill=text_muted, font=fonts["card_desc"])
        dy += 18

    # Divisória inferior + linha de ações
    div_y = y + h - 54
    draw.line([(x + 18, div_y), (x + w - 18, div_y)], fill=(38, 27, 56), width=1)

    # Link "Open Game" com ícone vetorial external-link (zero risco de glifo □)
    ix, iy = x + 18, div_y + 18
    draw.rounded_rectangle(
        [ix, iy + 2, ix + 10, iy + 12], radius=2, outline=purple_cta, width=1
    )
    draw.line([(ix + 5, iy + 7), (ix + 12, iy)], fill=purple_cta, width=2)
    draw.line([(ix + 8, iy), (ix + 12, iy)], fill=purple_cta, width=2)
    draw.line([(ix + 12, iy), (ix + 12, iy + 4)], fill=purple_cta, width=2)
    draw.text((ix + 19, div_y + 16), cta_label, fill=purple_cta, font=fonts["cta"])

    # 3 botões circulares no canto inferior direito (olho âmbar, lápis roxo, lixeira vermelha)
    btn_y = div_y + 12
    btn_specs = [
        (x + w - 110, (54, 40, 20), (234, 179, 8)),
        (x + w - 76, (45, 28, 68), (192, 132, 252)),
        (x + w - 42, (58, 22, 34), (248, 113, 113)),
    ]
    for bx, bfill, bcol in btn_specs:
        draw.ellipse([bx, btn_y, bx + 26, btn_y + 26], fill=bfill)
        draw.ellipse([bx + 8, btn_y + 8, bx + 18, btn_y + 18], outline=bcol, width=2)

    # Destaque neon-verde ao redor do card alvo (exatamente como o traço verde da Tatiana em exemplo_tati!)
    if is_highlighted:
        neon_green = (28, 232, 42)
        draw.rounded_rectangle(
            [x - 8, y - 8, x + w + 8, y + h + 8],
            radius=22,
            outline=neon_green,
            width=8,
        )


def render_activity_highlight_card_b64(
    *,
    title: str,
    activity_type: str = "games",
    description: str = "",
    levels: Optional[Iterable[str]] = None,
    siblings: Optional[List[Dict[str, Any]]] = None,
    total_count: Optional[int] = None,
    highlight_note: str = "",
    app_url: str = "tati-ai.vercel.app/dashboard",
) -> str:
    """
    Gera um PNG 1440x820 em base64 com fidelidade 1:1 ao Dashboard real do Taty's Hub,
    exibindo a grade real de atividades e destacando a atividade escolhida com contorno verde.
    """
    W, H = 1440, 820
    SIDEBAR_W = 232
    TOPBAR_H = 68

    bg_main = (11, 7, 18)
    bg_sidebar = (18, 10, 29)
    border_col = (36, 25, 54)
    text_white = (245, 243, 252)
    text_muted = (148, 137, 168)
    active_pill = (128, 86, 158)

    img = Image.new("RGB", (W, H), bg_main)
    draw = ImageDraw.Draw(img)

    fonts = {
        "brand": _load_font(17, bold=True),
        "brand_sub": _load_font(10, bold=True),
        "nav": _load_font(13, bold=False),
        "nav_active": _load_font(13, bold=True),
        "top_title": _load_font(18, bold=True),
        "top_sub": _load_font(10, bold=True),
        "grid_title": _load_font(19, bold=True),
        "ctrl": _load_font(13, bold=False),
        "btn": _load_font(13, bold=True),
        "pill": _load_font(11, bold=True),
        "pub": _load_font(12, bold=True),
        "card_title": _load_font(16, bold=True),
        "card_desc": _load_font(13, bold=False),
        "cta": _load_font(13, bold=True),
    }

    sec = _SECTION_META.get(
        (activity_type or "games").strip().lower(), _SECTION_META["games"]
    )

    # --- 1. SIDEBAR ESQUERDA (IDÊNTICA AO TATY'S HUB) ---
    draw.rectangle([0, 0, SIDEBAR_W, H], fill=bg_sidebar)
    draw.line([(SIDEBAR_W, 0), (SIDEBAR_W, H)], fill=border_col, width=1)

    # Logo oficial + "Taty's Hub / DASHBOARD"
    logo_ok = _paste_circular_avatar(img, _ASSETS_DIR / "tati_logo.png", (18, 16), 34)
    if not logo_ok:
        draw.ellipse([18, 16, 52, 50], fill=(168, 85, 247))
        draw.text((29, 23), "T", fill=text_white, font=fonts["brand"])
    draw.text((62, 16), "Taty's Hub", fill=text_white, font=fonts["brand"])
    draw.text((62, 37), "DASHBOARD", fill=text_muted, font=fonts["brand_sub"])

    # Itens de navegação reais
    ny = 76
    for label in _SIDEBAR_ITEMS:
        is_active = label == sec["nav"]
        if is_active:
            draw.rounded_rectangle(
                [12, ny - 7, SIDEBAR_W - 14, ny + 29], radius=10, fill=active_pill
            )
            _draw_nav_icon(draw, 26, ny + 3, label, text_white)
            draw.text((54, ny + 4), label, fill=text_white, font=fonts["nav_active"])
        else:
            _draw_nav_icon(draw, 26, ny + 3, label, text_muted)
            draw.text((54, ny + 4), label, fill=text_muted, font=fonts["nav"])
        ny += 45

    # Rodapé da sidebar (Go to Chat / Settings)
    draw.line([(16, H - 102), (SIDEBAR_W - 16, H - 102)], fill=border_col, width=1)
    draw.text((54, H - 84), "Go to Chat", fill=text_muted, font=fonts["nav"])
    draw.text((54, H - 44), "Settings", fill=text_muted, font=fonts["nav"])

    # --- 2. TOPBAR SUPERIOR ---
    draw.rectangle([SIDEBAR_W + 1, 0, W, TOPBAR_H], fill=(16, 9, 26))
    draw.line([(SIDEBAR_W + 1, TOPBAR_H), (W, TOPBAR_H)], fill=border_col, width=1)

    # Ícone menu hambúrguer + Título + Subtítulo
    hx = SIDEBAR_W + 30
    for dy in (27, 33, 39):
        draw.line([(hx, dy), (hx + 16, dy)], fill=text_muted, width=2)
    draw.text((hx + 34, 15), sec["title"], fill=text_white, font=fonts["top_title"])
    draw.text((hx + 34, 39), sec["subtitle"], fill=text_muted, font=fonts["top_sub"])

    # Sininho + Avatar Tatiana no canto superior direito
    bell_x = W - 92
    draw.arc([bell_x, 22, bell_x + 16, 40], 180, 360, fill=text_muted, width=2)
    draw.line([(bell_x - 2, 36), (bell_x + 18, 36)], fill=text_muted, width=2)
    avatar_ok = _paste_circular_avatar(
        img, _ASSETS_DIR / "teacher-tatiana.jpg", (W - 56, 17), 32
    )
    if not avatar_ok:
        draw.ellipse([W - 56, 17, W - 24, 49], fill=(147, 51, 234))

    # --- 3. CABEÇALHO DA GRADE DE ATIVIDADES ---
    gx = SIDEBAR_W + 76
    gy = TOPBAR_H + 34
    grid_right = W - 76

    _draw_nav_icon(draw, gx, gy + 4, sec["nav"], (168, 85, 247))
    draw.text(
        (gx + 26, gy), sec["grid_title"], fill=text_white, font=fonts["grid_title"]
    )

    # Dropdown "All Levels" com chevron vetorial limpo
    dd_x = gx + 195
    draw.rounded_rectangle(
        [dd_x, gy - 4, dd_x + 148, gy + 28],
        radius=8,
        fill=(22, 14, 34),
        outline=border_col,
        width=1,
    )
    draw.text((dd_x + 12, gy + 4), "All Levels", fill=text_white, font=fonts["ctrl"])
    draw.line(
        [(dd_x + 126, gy + 10), (dd_x + 131, gy + 15), (dd_x + 136, gy + 10)],
        fill=text_muted,
        width=2,
    )

    # Checkbox "Select All (N)"
    sa_x = dd_x + 170
    draw.rounded_rectangle(
        [sa_x, gy + 4, sa_x + 15, gy + 19], radius=3, outline=(90, 74, 120), width=1
    )
    count_label = int(total_count) if total_count else max(6, len(siblings or []) + 1)
    draw.text(
        (sa_x + 24, gy + 4),
        f"Select All ({count_label})",
        fill=text_muted,
        font=fonts["ctrl"],
    )

    # Botão "+ Add Game" roxo à direita
    add_w = 132
    draw.rounded_rectangle(
        [grid_right - add_w, gy - 6, grid_right, gy + 28],
        radius=10,
        fill=(146, 98, 178),
    )
    draw.text(
        (grid_right - add_w + 22, gy + 4),
        sec["add_btn"],
        fill=text_white,
        font=fonts["btn"],
    )

    # --- 4. GRADE 3x2 DE CARDS REAIS (CARD 0 = ATIVIDADE EM DESTAQUE VERDE) ---
    lvl_list = [
        str(lv).strip().upper() for lv in (levels or []) if str(lv).strip()
    ] or ["B1", "B2", "C1"]
    target_item = {
        "title": (title or "Character Adjectives").strip(),
        "description": (description or "Interactive WordWall language game.").strip(),
        "levels": lvl_list,
    }
    pool: List[Dict[str, Any]] = [target_item]
    for s in siblings or []:
        if str(s.get("title") or "").strip().lower() != target_item["title"].lower():
            pool.append(s)
        if len(pool) >= 6:
            break
    for fb in _FALLBACK_SIBLINGS:
        if len(pool) >= 6:
            break
        if fb["title"].lower() != target_item["title"].lower():
            pool.append(fb)

    cols = 3
    gap_x = 22
    gap_y = 22
    total_grid_w = grid_right - gx
    card_w = (total_grid_w - gap_x * (cols - 1)) // cols
    card_h = 205
    start_y = gy + 58

    for idx, card_item in enumerate(pool[:6]):
        row = idx // cols
        col = idx % cols
        cx = gx + col * (card_w + gap_x)
        cy = start_y + row * (card_h + gap_y)
        _draw_activity_card(
            draw,
            x=cx,
            y=cy,
            w=card_w,
            h=card_h,
            item=card_item,
            cta_label=sec["cta"],
            is_highlighted=(idx == 0),
            fonts=fonts,
        )

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")

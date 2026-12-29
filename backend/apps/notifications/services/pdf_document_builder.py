from __future__ import annotations

import logging
import re
import uuid
from html import escape as html_escape
from pathlib import Path
from typing import Any, Dict, List, Optional

from django.conf import settings
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

logger = logging.getLogger(__name__)


def _uploads_dir() -> Path:
    media_root = Path(
        str(getattr(settings, "MEDIA_ROOT", "") or "/app/media")
    ).resolve()
    out = (media_root / "agent_uploads").resolve()
    out.mkdir(parents=True, exist_ok=True)
    return out


def read_uploaded_file_text(file_path: str, max_chars: int = 30000) -> Dict[str, Any]:
    """Lê texto de um PDF, Word (.docx) ou TXT salvo em `media/agent_uploads/`."""
    raw = (file_path or "").strip()
    if not raw:
        return {"ok": False, "error": "Informe 'file_path'."}
    base = _uploads_dir()
    candidate = Path(raw)
    candidate = (
        (base / candidate.name).resolve()
        if not candidate.is_absolute()
        else candidate.resolve()
    )
    try:
        candidate.relative_to(base)
    except ValueError:
        return {"ok": False, "error": "Acesso negado fora da pasta de anexos."}
    if not candidate.is_file():
        return {"ok": False, "error": f"Arquivo '{raw}' não encontrado."}

    ext = candidate.suffix.lower()
    text_parts: List[str] = []
    try:
        if ext == ".pdf":
            from pypdf import PdfReader

            reader = PdfReader(str(candidate))
            for idx, page in enumerate(reader.pages, start=1):
                txt = (page.extract_text() or "").strip()
                if txt:
                    text_parts.append(f"--- Página {idx} ---\n{txt}")
        elif ext == ".docx":
            import docx

            doc = docx.Document(str(candidate))
            for p in doc.paragraphs:
                if p.text.strip():
                    text_parts.append(p.text.strip())
        elif ext in (".txt", ".csv", ".md"):
            text_parts.append(candidate.read_text(encoding="utf-8", errors="ignore"))
        else:
            return {
                "ok": True,
                "file_path": candidate.name,
                "note": f"Arquivo binário ({ext}, {candidate.stat().st_size} bytes) pronto para envio no WhatsApp.",
                "text": "",
            }
    except Exception as exc:
        return {"ok": False, "error": f"Erro ao ler '{candidate.name}': {exc}"}

    full_text = "\n\n".join(text_parts)
    return {
        "ok": True,
        "file_path": candidate.name,
        "char_count": len(full_text),
        "text": full_text[:max_chars],
        "truncated": len(full_text) > max_chars,
    }


def _safe_para_text(text: str) -> str:
    clean = html_escape((text or "").strip())
    # Converte negrito **texto** ou *texto* em <b>texto</b>
    clean = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", clean)
    return clean


def generate_pdf_document(
    *,
    title: str,
    filename: str = "Activities_Complete.pdf",
    sections: Optional[List[Dict[str, Any]]] = None,
    markdown_content: str = "",
) -> Dict[str, Any]:
    """
    Gera um arquivo PDF A4 limpo no estilo de `Grammar Activities.pdf` e salva em `media/agent_uploads/`.

    Aceita:
    - `sections`: lista estruturada:
        [
          {
            "heading": "Nível A1",
            "items": ["Present Simple", ...],             # opcional
            "subsections": [                              # opcional
              {"title": "Grammar", "items": ["Present Simple", ...]},
              {"title": "Reading", "items": ["Guess who?", ...]},
            ]
          }
        ]
    - OU `markdown_content`: texto livre em Markdown / tópicos (`*Nível A1*`, `## Reading`, `* item`).
    """
    clean_title = (title or "Activities – Taty's English Class").strip()[:180]
    safe_base = (
        re.sub(
            r"[^A-Za-z0-9._ -]+", "_", Path(filename or "Activities.pdf").stem
        ).strip("._ ")
        or "Activities"
    )
    display_name = f"{safe_base}.pdf"
    stored_name = f"pdf_{uuid.uuid4().hex[:10]}_{display_name[:60]}"
    out_path = _uploads_dir() / stored_name

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "TatiDocTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=16,
        leading=22,
        alignment=1,  # centralizado (igual Grammar Activities – Test English)
        spaceAfter=18,
    )
    level_style = ParagraphStyle(
        "TatiLevelHeading",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=12.5,
        leading=17,
        spaceBefore=14,
        spaceAfter=6,
    )
    sub_style = ParagraphStyle(
        "TatiSubHeading",
        parent=styles["Heading3"],
        fontName="Helvetica-Bold",
        fontSize=11,
        leading=15,
        leftIndent=6,
        spaceBefore=8,
        spaceAfter=4,
    )
    bullet_style = ParagraphStyle(
        "TatiBullet",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=10.5,
        leading=16,
        leftIndent=14,
        firstLineIndent=-8,
        spaceAfter=3,
    )
    body_style = ParagraphStyle(
        "TatiBody",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=10.5,
        leading=15,
        spaceAfter=5,
    )

    story: List[Any] = [Paragraph(_safe_para_text(clean_title), title_style)]

    if isinstance(sections, list) and sections:
        for sec in sections:
            if not isinstance(sec, dict):
                continue
            heading = str(
                sec.get("heading") or sec.get("title") or sec.get("level") or ""
            ).strip()
            if heading:
                story.append(Paragraph(_safe_para_text(heading), level_style))
            for item in sec.get("items") or []:
                txt = str(item or "").strip().lstrip("•*- ").strip()
                if txt:
                    story.append(Paragraph(f"•  {_safe_para_text(txt)}", bullet_style))
            for sub in sec.get("subsections") or []:
                if not isinstance(sub, dict):
                    continue
                sub_title = str(sub.get("title") or sub.get("category") or "").strip()
                if sub_title:
                    story.append(Paragraph(_safe_para_text(sub_title), sub_style))
                for item in sub.get("items") or []:
                    txt = str(item or "").strip().lstrip("•*- ").strip()
                    if txt:
                        story.append(
                            Paragraph(f"•  {_safe_para_text(txt)}", bullet_style)
                        )
    elif (markdown_content or "").strip():
        for raw_line in markdown_content.splitlines():
            line = raw_line.strip()
            if not line:
                story.append(Spacer(1, 4))
                continue
            if line.startswith("### "):
                story.append(
                    Paragraph(_safe_para_text(line[4:].strip("* ")), sub_style)
                )
            elif line.startswith("## ") or line.startswith("# "):
                story.append(
                    Paragraph(
                        _safe_para_text(line.lstrip("# ").strip("* ")), level_style
                    )
                )
            elif re.match(r"^\*{1,2}[^*]+\*{1,2}:?$", line):
                # Linha estilo *Nível A1* ou **Grammar**
                heading_clean = line.strip("* :")
                is_lvl = bool(
                    re.search(
                        r"\b(n[ií]vel|level|a1|a2|b1|b2|c1|c2)\b",
                        heading_clean,
                        re.IGNORECASE,
                    )
                )
                story.append(
                    Paragraph(
                        _safe_para_text(heading_clean),
                        level_style if is_lvl else sub_style,
                    )
                )
            elif re.match(r"^[•*\-]\s+", line):
                item_txt = re.sub(r"^[•*\-]\s+", "", line).strip()
                story.append(Paragraph(f"•  {_safe_para_text(item_txt)}", bullet_style))
            else:
                story.append(Paragraph(_safe_para_text(line), body_style))
    else:
        return {
            "ok": False,
            "error": "Informe 'sections' ou 'markdown_content' para gerar o PDF.",
        }

    doc = SimpleDocTemplate(
        str(out_path),
        pagesize=A4,
        leftMargin=2.2 * cm,
        rightMargin=2.2 * cm,
        topMargin=2.0 * cm,
        bottomMargin=2.0 * cm,
        title=clean_title,
    )
    doc.build(story)

    size_bytes = out_path.stat().st_size if out_path.is_file() else 0
    return {
        "ok": True,
        "file_path": stored_name,
        "file_name": display_name,
        "size_bytes": size_bytes,
        "message": (
            f"PDF '{display_name}' gerado com sucesso ({size_bytes} bytes). "
            f"Para enviar no WhatsApp, chame tati_send_whatsapp_message passando "
            f"file_path='{stored_name}' e file_name='{display_name}'."
        ),
    }


_CATALOG_LEVEL_ORDER = [
    ("A1", "Nível A1"),
    ("A2", "Nível A2"),
    ("B1", "Nível B1"),
    ("B1+", "Nível B1+"),
    ("B2", "Nível B2"),
    ("C1", "Nível C1 e C2"),
]

_CATALOG_CATEGORY_LABELS = {
    "grammar": "Grammar",
    "reading": "Reading",
    "listening": "Listening",
    "vocabulary": "Vocabulary",
}


def build_activities_catalog_pdf_and_text(
    *,
    categories: Optional[List[str]] = None,
    levels: Optional[List[str]] = None,
    title: str = "All Activities – Test English",
    filename: str = "All_Activities_Test_English.pdf",
) -> Dict[str, Any]:
    """
    Constrói de forma 100% determinística (direto do catálogo real `te_english_data.json`,
    sem omissões de LLM) tanto o PDF A4 limpo (idêntico ao estilo `Grammar Activities.pdf`)
    quanto o texto completo formatado para WhatsApp, separado por Nível -> Categoria -> Tópicos.
    """
    import json

    data_file = (
        Path(__file__).resolve().parents[2]
        / "activities"
        / "data"
        / "te_english_data.json"
    )
    if not data_file.is_file():
        return {"ok": False, "error": f"Catálogo não encontrado em {data_file}."}

    catalog = json.loads(data_file.read_text(encoding="utf-8"))
    req_cats = [
        str(c).strip().lower()
        for c in (categories or ["grammar", "reading", "listening", "vocabulary"])
        if str(c).strip().lower() in _CATALOG_CATEGORY_LABELS
    ]
    if not req_cats:
        req_cats = ["grammar", "reading", "listening", "vocabulary"]

    req_levels_upper = {
        str(lv).strip().upper() for lv in (levels or []) if str(lv).strip()
    }

    sections: List[Dict[str, Any]] = []
    wa_lines: List[str] = [f"*{title}*", ""]
    total_items = 0

    for lvl_key, lvl_label in _CATALOG_LEVEL_ORDER:
        if (
            req_levels_upper
            and lvl_key.upper() not in req_levels_upper
            and not (
                lvl_key == "C1"
                and ("C2" in req_levels_upper or "C1 E C2" in req_levels_upper)
            )
        ):
            continue

        subsections: List[Dict[str, Any]] = []
        lvl_wa_lines: List[str] = [f"*{lvl_label}*"]

        for cat_key in req_cats:
            cat_dict = catalog.get(cat_key) or {}
            raw_items = cat_dict.get(lvl_key) or []
            seen: set[str] = set()
            clean_titles: List[str] = []
            for entry in raw_items:
                t = (
                    str((entry or {}).get("title") or "").strip()
                    if isinstance(entry, dict)
                    else str(entry or "").strip()
                )
                if t and t.lower() not in seen:
                    seen.add(t.lower())
                    clean_titles.append(t)
            if not clean_titles:
                continue

            cat_label = _CATALOG_CATEGORY_LABELS[cat_key]
            subsections.append({"title": cat_label, "items": clean_titles})
            total_items += len(clean_titles)

            lvl_wa_lines.append(f"*{cat_label}*")
            for t in clean_titles:
                lvl_wa_lines.append(f"* {t}")
            lvl_wa_lines.append("")

        if subsections:
            sections.append({"heading": lvl_label, "subsections": subsections})
            wa_lines.extend(lvl_wa_lines)

    if not sections:
        return {
            "ok": False,
            "error": "Nenhuma atividade encontrada para os níveis/categorias informados.",
        }

    pdf_res = generate_pdf_document(
        title=title,
        filename=filename,
        sections=sections,
    )
    if not pdf_res.get("ok"):
        return pdf_res

    return {
        **pdf_res,
        "total_items": total_items,
        "levels_count": len(sections),
        "categories": req_cats,
        "whatsapp_text": "\n".join(wa_lines).strip(),
    }

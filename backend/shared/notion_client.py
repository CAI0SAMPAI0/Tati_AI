import logging
import re
from typing import Any, Dict, List, Optional

import httpx
from django.core.cache import cache

logger = logging.getLogger(__name__)

NOTION_API_VERSION = "2022-06-28"
NOTION_BASE_URL = "https://api.notion.com/v1"


def _rich_text_to_plain(arr: Any) -> str:
    if not isinstance(arr, list):
        return ""
    return "".join(
        str(t.get("plain_text") or "")
        for t in arr
        if isinstance(t, dict)
    ).strip()


def extract_notion_title(obj: Dict[str, Any]) -> str:
    obj_type = obj.get("object")
    if obj_type in ("database", "data_source"):
        txt = _rich_text_to_plain(obj.get("title"))
        if txt:
            return txt

    props = obj.get("properties") if isinstance(obj.get("properties"), dict) else {}
    for prop_val in props.values():
        if isinstance(prop_val, dict) and prop_val.get("type") == "title":
            txt = _rich_text_to_plain(prop_val.get("title"))
            if txt:
                return txt

    # Fallback: top-level title array
    txt = _rich_text_to_plain(obj.get("title"))
    if txt:
        return txt

    return "Untitled Notion Item"


def infer_notion_category(title: str, resource_type: str = "page", is_wiki: bool = False) -> str:
    t = (title or "").lower()
    if is_wiki or "wiki" in t or "knowledge" in t or "manual" in t or "docs" in t:
        return "wiki"
    if any(k in t for k in ("lesson", "aula", "plan", "plano", "curso", "imers")):
        return "lesson_plans"
    if any(k in t for k in ("student", "aluno", "people", "turma", "class")):
        return "student_notes"
    if any(k in t for k in ("vocab", "flashcard", "word", "gloss")):
        return "vocabulary"
    if any(k in t for k in ("exam", "prova", "test", "quiz", "avalia")):
        return "exams"
    if any(k in t for k in ("prompt", "rubric")):
        return "prompts"
    if resource_type == "database":
        return "materials"
    return "general"


def markdown_to_notion_blocks(markdown_text: str, max_blocks: int = 80) -> List[Dict[str, Any]]:
    """
    Converts simple Markdown (headings, bullets, numbered items, to-dos, quotes, paragraphs)
    into official Notion API block objects (each text chunk <= 1900 chars).
    """
    blocks: List[Dict[str, Any]] = []
    if not markdown_text:
        return blocks

    def _rt(text: str) -> List[Dict[str, Any]]:
        clean = (text or "").strip()
        if not clean:
            return []
        chunks = [clean[i : i + 1900] for i in range(0, len(clean), 1900)]
        return [{"type": "text", "text": {"content": ch}} for ch in chunks[:5]]

    for raw_line in markdown_text.replace("\r\n", "\n").splitlines():
        if len(blocks) >= max_blocks:
            break
        line = raw_line.strip()
        if not line:
            continue
        if line in ("---", "***", "___"):
            blocks.append({"object": "block", "type": "divider", "divider": {}})
            continue
        if line.startswith("### "):
            blocks.append({
                "object": "block",
                "type": "heading_3",
                "heading_3": {"rich_text": _rt(line[4:])},
            })
        elif line.startswith("## "):
            blocks.append({
                "object": "block",
                "type": "heading_2",
                "heading_2": {"rich_text": _rt(line[3:])},
            })
        elif line.startswith("# "):
            blocks.append({
                "object": "block",
                "type": "heading_1",
                "heading_1": {"rich_text": _rt(line[2:])},
            })
        elif re.match(r"^[-*]\s+\[( |x|X)\]\s+", line):
            checked = bool(re.match(r"^[-*]\s+\[(x|X)\]\s+", line))
            body = re.sub(r"^[-*]\s+\[( |x|X)\]\s+", "", line)
            blocks.append({
                "object": "block",
                "type": "to_do",
                "to_do": {"rich_text": _rt(body), "checked": checked},
            })
        elif re.match(r"^[-*•]\s+", line):
            body = re.sub(r"^[-*•]\s+", "", line)
            blocks.append({
                "object": "block",
                "type": "bulleted_list_item",
                "bulleted_list_item": {"rich_text": _rt(body)},
            })
        elif re.match(r"^\d+\.\s+", line):
            body = re.sub(r"^\d+\.\s+", "", line)
            blocks.append({
                "object": "block",
                "type": "numbered_list_item",
                "numbered_list_item": {"rich_text": _rt(body)},
            })
        elif line.startswith("> "):
            blocks.append({
                "object": "block",
                "type": "quote",
                "quote": {"rich_text": _rt(line[2:])},
            })
        else:
            blocks.append({
                "object": "block",
                "type": "paragraph",
                "paragraph": {"rich_text": _rt(line)},
            })

    return blocks


class NotionClient:
    """
    Official Notion REST API helper scoped strictly to the caller's per-account token.
    Supports full pagination (all pages, databases & Wikis), reading page blocks,
    creating rich pages, and appending content.
    """

    @staticmethod
    def _headers(token: str) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_API_VERSION,
            "Content-Type": "application/json",
        }

    @classmethod
    def list_all_accessible_items(
        cls,
        token: str,
        max_items: int = 200,
        query: Optional[str] = None,
        cache_key_user: Optional[str] = None,
        bypass_cache: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Paginates through POST /v1/search to fetch ALL accessible pages, databases,
        and Wikis shared with the integration (not just the first 25).
        Enriches each item with parent_id, parent_title, is_wiki, and suggested_category.
        """
        cache_key = f"tati:notion_items:v1:{cache_key_user}" if (cache_key_user and not query) else None
        if cache_key and not bypass_cache:
            try:
                cached = cache.get(cache_key)
                if isinstance(cached, list):
                    return cached
            except Exception:
                pass

        headers = cls._headers(token)
        raw_results: List[Dict[str, Any]] = []
        cursor: Optional[str] = None
        pages_fetched = 0

        with httpx.Client(timeout=15.0) as client:
            while len(raw_results) < max_items and pages_fetched < 6:
                body: Dict[str, Any] = {
                    "page_size": min(100, max_items - len(raw_results)),
                    "sort": {"direction": "descending", "timestamp": "last_edited_time"},
                }
                if query:
                    body["query"] = query
                if cursor:
                    body["start_cursor"] = cursor

                res = client.post(f"{NOTION_BASE_URL}/search", headers=headers, json=body)
                if res.status_code != 200:
                    logger.warning(f"[NotionClient] /v1/search returned {res.status_code}: {res.text[:200]}")
                    break

                data = res.json()
                batch = data.get("results") or []
                raw_results.extend(batch)
                pages_fetched += 1

                if not data.get("has_more") or not data.get("next_cursor"):
                    break
                cursor = data.get("next_cursor")

        # Build title lookup map so we can show parent breadcrumbs (e.g. "Programação › IA Wiki")
        id_to_title: Dict[str, str] = {}
        parsed: List[Dict[str, Any]] = []
        seen_ids: set[str] = set()

        for item in raw_results:
            if not isinstance(item, dict):
                continue
            if item.get("archived") or item.get("in_trash"):
                continue
            obj_type = item.get("object")
            if obj_type not in ("page", "database", "data_source"):
                continue
            item_id = str(item.get("id") or "").strip()
            if not item_id or item_id in seen_ids:
                continue
            seen_ids.add(item_id)

            title = extract_notion_title(item)
            id_to_title[item_id] = title

            parent = item.get("parent") if isinstance(item.get("parent"), dict) else {}
            parent_type = parent.get("type") or ""
            parent_id = parent.get("page_id") or parent.get("database_id") or ""
            res_type = "database" if obj_type in ("database", "data_source") else "page"
            is_wiki = bool(item.get("is_wiki")) or ("wiki" in title.lower())

            parsed.append(
                {
                    "page_id": item_id,
                    "title": title,
                    "url": str(item.get("url") or ""),
                    "resource_type": res_type,
                    "is_wiki": is_wiki,
                    "parent_type": parent_type,
                    "parent_id": str(parent_id),
                    "parent_title": "",
                    "suggested_category": infer_notion_category(title, res_type, is_wiki),
                    "last_edited_time": item.get("last_edited_time"),
                }
            )

        for entry in parsed:
            pid = entry.get("parent_id")
            if pid and pid in id_to_title:
                entry["parent_title"] = id_to_title[pid]
                if "wiki" in id_to_title[pid].lower():
                    entry["is_wiki"] = True
                    if entry["suggested_category"] == "general":
                        entry["suggested_category"] = "wiki"

        if cache_key:
            try:
                cache.set(cache_key, parsed, timeout=60)
            except Exception:
                pass

        return parsed

    @classmethod
    def read_page_content(cls, token: str, page_id: str, max_blocks: int = 40) -> Dict[str, Any]:
        """
        Reads title, metadata, text blocks, and child pages/databases of a Notion page or Wiki.
        """
        headers = cls._headers(token)
        clean_id = (page_id or "").strip()
        if not clean_id:
            return {"ok": False, "error": "Missing page_id."}

        with httpx.Client(timeout=15.0) as client:
            meta_res = client.get(f"{NOTION_BASE_URL}/pages/{clean_id}", headers=headers)
            title = ""
            url = ""
            if meta_res.status_code == 200:
                meta = meta_res.json()
                title = extract_notion_title(meta)
                url = meta.get("url", "")
            else:
                db_res = client.get(f"{NOTION_BASE_URL}/databases/{clean_id}", headers=headers)
                if db_res.status_code == 200:
                    db_meta = db_res.json()
                    title = extract_notion_title(db_meta)
                    url = db_meta.get("url", "")
                    # Query up to 15 rows of the database
                    q_res = client.post(
                        f"{NOTION_BASE_URL}/databases/{clean_id}/query",
                        headers=headers,
                        json={"page_size": 15},
                    )
                    rows = []
                    if q_res.status_code == 200:
                        for row in q_res.json().get("results") or []:
                            rows.append({"id": row.get("id"), "title": extract_notion_title(row), "url": row.get("url", "")})
                    return {
                        "ok": True,
                        "type": "database",
                        "page_id": clean_id,
                        "title": title,
                        "url": url,
                        "rows": rows,
                        "text": "\n".join(f"- {r['title']} (id: {r['id']})" for r in rows) or "(Empty database)",
                    }
                return {
                    "ok": False,
                    "error": f"Could not access Notion item {clean_id} (status {meta_res.status_code}).",
                }

            blocks_res = client.get(
                f"{NOTION_BASE_URL}/blocks/{clean_id}/children",
                headers=headers,
                params={"page_size": max_blocks},
            )
            lines: List[str] = []
            child_pages: List[Dict[str, str]] = []
            if blocks_res.status_code == 200:
                for blk in blocks_res.json().get("results") or []:
                    btype = blk.get("type") or ""
                    bdata = blk.get(btype) if isinstance(blk.get(btype), dict) else {}
                    if btype == "child_page":
                        cp_title = bdata.get("title") or "Untitled subpage"
                        child_pages.append({"id": blk.get("id", ""), "title": cp_title})
                        lines.append(f"[Subpage] {cp_title} (id: {blk.get('id', '')})")
                    elif btype == "child_database":
                        cd_title = bdata.get("title") or "Untitled database"
                        child_pages.append({"id": blk.get("id", ""), "title": cd_title})
                        lines.append(f"[Sub-Database] {cd_title} (id: {blk.get('id', '')})")
                    elif "rich_text" in bdata:
                        txt = _rich_text_to_plain(bdata.get("rich_text"))
                        if txt:
                            prefix = "# " if btype == "heading_1" else ("## " if btype == "heading_2" else ("### " if btype == "heading_3" else ("- " if btype == "bulleted_list_item" else "")))
                            lines.append(f"{prefix}{txt}")

            full_text = "\n".join(lines).strip()
            if len(full_text) > 3500:
                full_text = full_text[:3497] + "..."

            return {
                "ok": True,
                "type": "page",
                "page_id": clean_id,
                "title": title,
                "url": url,
                "child_pages": child_pages,
                "text": full_text or "(Page currently has no text blocks)",
            }

    @classmethod
    def create_page(
        cls,
        token: str,
        parent_page_id: str,
        title: str,
        markdown_content: str = "",
        parent_type: str = "page_id",
        cache_key_user: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Creates a real Notion page under a parent page or database using official Notion API.
        """
        headers = cls._headers(token)
        clean_parent = (parent_page_id or "").strip()
        clean_title = (title or "New Page from Hermes").strip()[:200]
        if not clean_parent:
            return {"ok": False, "error": "No parent_page_id available. Please set a Default Parent Page or specify a target Notion page."}

        blocks = markdown_to_notion_blocks(markdown_content)

        if parent_type == "database_id":
            # Look up the title property name on the target database
            title_prop_name = "Name"
            try:
                with httpx.Client(timeout=10.0) as client:
                    db_r = client.get(f"{NOTION_BASE_URL}/databases/{clean_parent}", headers=headers)
                    if db_r.status_code == 200:
                        props = db_r.json().get("properties") or {}
                        for pname, pval in props.items():
                            if isinstance(pval, dict) and pval.get("type") == "title":
                                title_prop_name = pname
                                break
            except Exception:
                pass
            payload: Dict[str, Any] = {
                "parent": {"database_id": clean_parent},
                "properties": {
                    title_prop_name: {"title": [{"text": {"content": clean_title}}]},
                },
            }
        else:
            payload = {
                "parent": {"page_id": clean_parent},
                "properties": {
                    "title": {"title": [{"text": {"content": clean_title}}]},
                },
            }

        if blocks:
            payload["children"] = blocks

        with httpx.Client(timeout=20.0) as client:
            res = client.post(f"{NOTION_BASE_URL}/pages", headers=headers, json=payload)
            if res.status_code in (200, 201):
                created = res.json()
                if cache_key_user:
                    try:
                        cache.delete(f"tati:notion_items:v1:{cache_key_user}")
                    except Exception:
                        pass
                return {
                    "ok": True,
                    "action": "create_page",
                    "page_id": created.get("id", ""),
                    "title": clean_title,
                    "url": created.get("url", ""),
                }
            err_msg = ""
            try:
                err_msg = res.json().get("message", "")
            except Exception:
                err_msg = res.text[:250]
            return {
                "ok": False,
                "action": "create_page",
                "status_code": res.status_code,
                "error": f"Notion API rejected page creation ({res.status_code}): {err_msg}",
            }

    @classmethod
    def append_blocks(cls, token: str, page_id: str, markdown_content: str) -> Dict[str, Any]:
        """
        Appends formatted Markdown blocks to an existing Notion page.
        """
        headers = cls._headers(token)
        clean_id = (page_id or "").strip()
        blocks = markdown_to_notion_blocks(markdown_content)
        if not clean_id or not blocks:
            return {"ok": False, "error": "Missing page_id or content to append."}

        with httpx.Client(timeout=20.0) as client:
            res = client.patch(
                f"{NOTION_BASE_URL}/blocks/{clean_id}/children",
                headers=headers,
                json={"children": blocks},
            )
            if res.status_code in (200, 201):
                return {
                    "ok": True,
                    "action": "append_blocks",
                    "page_id": clean_id,
                    "blocks_added": len(blocks),
                }
            err_msg = ""
            try:
                err_msg = res.json().get("message", "")
            except Exception:
                err_msg = res.text[:250]
            return {
                "ok": False,
                "action": "append_blocks",
                "status_code": res.status_code,
                "error": f"Notion API rejected append ({res.status_code}): {err_msg}",
            }

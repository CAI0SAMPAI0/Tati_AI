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
        str(t.get("plain_text") or "") for t in arr if isinstance(t, dict)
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


def infer_notion_category(
    title: str, resource_type: str = "page", is_wiki: bool = False
) -> str:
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


def markdown_to_notion_blocks(
    markdown_text: str, max_blocks: int = 80
) -> List[Dict[str, Any]]:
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
            blocks.append(
                {
                    "object": "block",
                    "type": "heading_3",
                    "heading_3": {"rich_text": _rt(line[4:])},
                }
            )
        elif line.startswith("## "):
            blocks.append(
                {
                    "object": "block",
                    "type": "heading_2",
                    "heading_2": {"rich_text": _rt(line[3:])},
                }
            )
        elif line.startswith("# "):
            blocks.append(
                {
                    "object": "block",
                    "type": "heading_1",
                    "heading_1": {"rich_text": _rt(line[2:])},
                }
            )
        elif re.match(r"^[-*]\s+\[( |x|X)\]\s+", line):
            checked = bool(re.match(r"^[-*]\s+\[(x|X)\]\s+", line))
            body = re.sub(r"^[-*]\s+\[( |x|X)\]\s+", "", line)
            blocks.append(
                {
                    "object": "block",
                    "type": "to_do",
                    "to_do": {"rich_text": _rt(body), "checked": checked},
                }
            )
        elif re.match(r"^[-*•]\s+", line):
            body = re.sub(r"^[-*•]\s+", "", line)
            blocks.append(
                {
                    "object": "block",
                    "type": "bulleted_list_item",
                    "bulleted_list_item": {"rich_text": _rt(body)},
                }
            )
        elif re.match(r"^\d+\.\s+", line):
            body = re.sub(r"^\d+\.\s+", "", line)
            blocks.append(
                {
                    "object": "block",
                    "type": "numbered_list_item",
                    "numbered_list_item": {"rich_text": _rt(body)},
                }
            )
        elif line.startswith("> "):
            blocks.append(
                {
                    "object": "block",
                    "type": "quote",
                    "quote": {"rich_text": _rt(line[2:])},
                }
            )
        else:
            blocks.append(
                {
                    "object": "block",
                    "type": "paragraph",
                    "paragraph": {"rich_text": _rt(line)},
                }
            )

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
        cache_key = (
            f"tati:notion_items:v1:{cache_key_user}"
            if (cache_key_user and not query)
            else None
        )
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
                    "sort": {
                        "direction": "descending",
                        "timestamp": "last_edited_time",
                    },
                }
                if query:
                    body["query"] = query
                if cursor:
                    body["start_cursor"] = cursor

                res = client.post(
                    f"{NOTION_BASE_URL}/search", headers=headers, json=body
                )
                if res.status_code != 200:
                    logger.warning(
                        f"[NotionClient] /v1/search returned {res.status_code}: {res.text[:200]}"
                    )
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
                    "suggested_category": infer_notion_category(
                        title, res_type, is_wiki
                    ),
                    "last_edited_time": item.get("last_edited_time"),
                }
            )

        # Build hierarchy metadata (parent breadcrumbs, subpage detection, descendant counts)
        id_by_norm: Dict[str, Dict[str, Any]] = {}
        for entry in parsed:
            norm = cls.normalize_id(entry.get("page_id", ""))
            if norm:
                id_by_norm[norm] = entry

        for entry in parsed:
            pid = entry.get("parent_id")
            pid_norm = cls.normalize_id(pid or "")
            if pid and pid in id_to_title:
                entry["parent_title"] = id_to_title[pid]
                if "wiki" in id_to_title[pid].lower():
                    entry["is_wiki"] = True
                    if entry["suggested_category"] == "general":
                        entry["suggested_category"] = "wiki"
            entry["is_subpage"] = bool(pid_norm and pid_norm in id_by_norm)
            entry["subpage_count"] = 0
            entry["subpages_preview"] = []

        # Walk ancestor chain to find root ancestor and populate descendant subpage counts/previews
        for entry in parsed:
            cur_parent = cls.normalize_id(entry.get("parent_id") or "")
            visited: set[str] = {cls.normalize_id(entry.get("page_id", ""))}
            ancestors: List[Dict[str, Any]] = []
            while cur_parent and cur_parent in id_by_norm and cur_parent not in visited:
                visited.add(cur_parent)
                parent_entry = id_by_norm[cur_parent]
                ancestors.append(parent_entry)
                cur_parent = cls.normalize_id(parent_entry.get("parent_id") or "")
            if ancestors:
                entry["root_ancestor_id"] = ancestors[-1]["page_id"]
                entry["root_ancestor_title"] = ancestors[-1]["title"]
                for anc in ancestors:
                    anc["subpage_count"] = int(anc.get("subpage_count") or 0) + 1
                    prev_list = anc.setdefault("subpages_preview", [])
                    if len(prev_list) < 8 and entry["title"] not in prev_list:
                        prev_list.append(entry["title"])
            else:
                entry["root_ancestor_id"] = entry["page_id"]
                entry["root_ancestor_title"] = entry["title"]

        if cache_key:
            try:
                cache.set(cache_key, parsed, timeout=60)
            except Exception:
                pass

        return parsed

    @staticmethod
    def normalize_id(raw_id: str) -> str:
        return re.sub(r"[^0-9a-f]", "", str(raw_id or "").strip().lower())

    @classmethod
    def filter_items_by_selected_roots(
        cls,
        items: List[Dict[str, Any]],
        selected_ids: List[str],
    ) -> List[Dict[str, Any]]:
        """
        Filters Notion items to ONLY those explicitly selected by the user PLUS
        all nested descendant subpages inside those selected pages (automatically included).
        """
        selected_norm = {
            cls.normalize_id(pid)
            for pid in (selected_ids or [])
            if cls.normalize_id(pid)
        }
        if not selected_norm:
            return list(items or [])

        by_norm: Dict[str, Dict[str, Any]] = {}
        for it in items or []:
            if not isinstance(it, dict):
                continue
            nid = cls.normalize_id(it.get("page_id", ""))
            if nid:
                by_norm[nid] = it

        allowed: List[Dict[str, Any]] = []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            nid = cls.normalize_id(it.get("page_id", ""))
            if not nid:
                continue
            if nid in selected_norm:
                allowed.append(it)
                continue
            # Walk up parent_id chain to see if ANY ancestor is selected -> automatic subpage access
            cur_parent = cls.normalize_id(it.get("parent_id") or "")
            visited = {nid}
            matched = False
            while cur_parent and cur_parent not in visited:
                if cur_parent in selected_norm:
                    matched = True
                    break
                visited.add(cur_parent)
                parent_obj = by_norm.get(cur_parent)
                if not parent_obj:
                    break
                cur_parent = cls.normalize_id(parent_obj.get("parent_id") or "")
            if matched:
                allowed.append(it)

        return allowed

    @classmethod
    def is_page_in_allowed_scope(
        cls,
        token: str,
        page_id: str,
        selected_ids: List[str],
        live_items: Optional[List[Dict[str, Any]]] = None,
        max_depth: int = 5,
    ) -> bool:
        """
        Checks whether `page_id` is either directly selected by the user OR a nested subpage
        inside one of their selected pages (walking up parent pointers if not cached in live_items).
        """
        selected_norm = {
            cls.normalize_id(pid)
            for pid in (selected_ids or [])
            if cls.normalize_id(pid)
        }
        if not selected_norm:
            return True
        target_norm = cls.normalize_id(page_id)
        if not target_norm:
            return False
        if target_norm in selected_norm:
            return True

        # Fast path: check in already-loaded live_items hierarchy
        if live_items:
            filtered = cls.filter_items_by_selected_roots(live_items, selected_ids)
            if any(
                cls.normalize_id(it.get("page_id", "")) == target_norm
                for it in filtered
            ):
                return True

        # Fallback: walk up Notion API parent pointers (handles deeply nested subpages not in top search)
        if not token:
            return False
        headers = cls._headers(token)
        cur_id = str(page_id or "").strip()
        visited = {target_norm}
        try:
            with httpx.Client(timeout=8.0) as client:
                for _ in range(max_depth):
                    res = client.get(
                        f"{NOTION_BASE_URL}/pages/{cur_id}", headers=headers
                    )
                    if res.status_code != 200:
                        res = client.get(
                            f"{NOTION_BASE_URL}/databases/{cur_id}", headers=headers
                        )
                    if res.status_code != 200:
                        return False
                    parent = res.json().get("parent") or {}
                    next_id = str(
                        parent.get("page_id") or parent.get("database_id") or ""
                    ).strip()
                    next_norm = cls.normalize_id(next_id)
                    if not next_norm or next_norm in visited:
                        return False
                    if next_norm in selected_norm:
                        return True
                    visited.add(next_norm)
                    cur_id = next_id
        except Exception as exc:
            logger.debug(
                f"[NotionClient] Scope ancestor check failed for {page_id}: {exc}"
            )
        return False

    @classmethod
    def _extract_block_lines(
        cls,
        client: httpx.Client,
        headers: Dict[str, str],
        block_id: str,
        max_blocks: int = 50,
        child_pages: Optional[List[Dict[str, str]]] = None,
        nest_depth: int = 0,
    ) -> List[str]:
        """Reads block children (including nested toggles/callouts/columns up to depth 1)."""
        lines: List[str] = []
        blocks_res = client.get(
            f"{NOTION_BASE_URL}/blocks/{block_id}/children",
            headers=headers,
            params={"page_size": min(100, max_blocks)},
        )
        if blocks_res.status_code != 200:
            return lines

        for blk in blocks_res.json().get("results") or []:
            btype = blk.get("type") or ""
            bdata = blk.get(btype) if isinstance(blk.get(btype), dict) else {}
            if btype == "child_page":
                cp_title = bdata.get("title") or "Untitled subpage"
                cp_id = str(blk.get("id") or "")
                if child_pages is not None and cp_id:
                    child_pages.append({"id": cp_id, "title": cp_title, "type": "page"})
                lines.append(f"[Subpage] {cp_title} (id: {cp_id})")
            elif btype == "child_database":
                cd_title = bdata.get("title") or "Untitled database"
                cd_id = str(blk.get("id") or "")
                if child_pages is not None and cd_id:
                    child_pages.append(
                        {"id": cd_id, "title": cd_title, "type": "database"}
                    )
                lines.append(f"[Sub-Database] {cd_title} (id: {cd_id})")
            elif btype == "link_to_page":
                linked_id = str(bdata.get("page_id") or bdata.get("database_id") or "")
                if linked_id:
                    if child_pages is not None:
                        child_pages.append(
                            {
                                "id": linked_id,
                                "title": f"Linked Page ({linked_id[:8]})",
                                "type": "page",
                            }
                        )
                    lines.append(f"[Linked Page] (id: {linked_id})")
            elif "rich_text" in bdata:
                txt = _rich_text_to_plain(bdata.get("rich_text"))
                if txt:
                    prefix = (
                        "# "
                        if btype == "heading_1"
                        else (
                            "## "
                            if btype == "heading_2"
                            else (
                                "### "
                                if btype == "heading_3"
                                else (
                                    "- "
                                    if btype in ("bulleted_list_item", "to_do")
                                    else ""
                                )
                            )
                        )
                    )
                    lines.append(f"{prefix}{txt}")

            # Recurse into layout/container blocks (toggle, callout, column_list, column, synced_block)
            if (
                nest_depth < 1
                and blk.get("has_children")
                and btype
                in (
                    "toggle",
                    "callout",
                    "column_list",
                    "column",
                    "synced_block",
                    "bulleted_list_item",
                    "numbered_list_item",
                )
                and len(lines) < max_blocks
            ):
                nested = cls._extract_block_lines(
                    client,
                    headers,
                    str(blk.get("id") or ""),
                    max_blocks=min(20, max_blocks - len(lines)),
                    child_pages=child_pages,
                    nest_depth=nest_depth + 1,
                )
                lines.extend(nested)
        return lines

    @classmethod
    def list_subpages(
        cls,
        token: str,
        page_id: str,
        max_depth: int = 2,
        max_pages: int = 30,
    ) -> Dict[str, Any]:
        """
        Lists nested subpages and child databases inside a Notion page or Wiki
        (up to `max_depth` levels deep), combining direct child blocks and database rows.
        """
        headers = cls._headers(token)
        clean_id = (page_id or "").strip()
        if not clean_id:
            return {"ok": False, "error": "Missing page_id.", "subpages": []}

        subpages: List[Dict[str, Any]] = []
        seen_ids: set[str] = {clean_id}
        root_title = ""

        def _walk(
            client: httpx.Client, current_id: str, path_prefix: str, depth: int
        ) -> None:
            if depth > max_depth or len(subpages) >= max_pages:
                return
            found_children: List[Dict[str, str]] = []
            cls._extract_block_lines(
                client,
                headers,
                current_id,
                max_blocks=80,
                child_pages=found_children,
                nest_depth=0,
            )
            # Also handle databases whose rows are child pages
            if not found_children:
                q_res = client.post(
                    f"{NOTION_BASE_URL}/databases/{current_id}/query",
                    headers=headers,
                    json={"page_size": min(25, max_pages)},
                )
                if q_res.status_code == 200:
                    for row in q_res.json().get("results") or []:
                        rid = str(row.get("id") or "")
                        if rid:
                            found_children.append(
                                {
                                    "id": rid,
                                    "title": extract_notion_title(row),
                                    "type": "page",
                                }
                            )

            for ch in found_children:
                if len(subpages) >= max_pages:
                    break
                cid = ch.get("id", "")
                if not cid or cid in seen_ids:
                    continue
                seen_ids.add(cid)
                ctitle = ch.get("title") or "Untitled subpage"
                full_path = f"{path_prefix} › {ctitle}" if path_prefix else ctitle
                subpages.append(
                    {
                        "page_id": cid,
                        "title": ctitle,
                        "type": ch.get("type", "page"),
                        "depth": depth,
                        "path": full_path,
                    }
                )
                if depth < max_depth and ch.get("type", "page") == "page":
                    _walk(client, cid, full_path, depth + 1)

        with httpx.Client(timeout=18.0) as client:
            meta_res = client.get(
                f"{NOTION_BASE_URL}/pages/{clean_id}", headers=headers
            )
            if meta_res.status_code == 200:
                root_title = extract_notion_title(meta_res.json())
            else:
                db_res = client.get(
                    f"{NOTION_BASE_URL}/databases/{clean_id}", headers=headers
                )
                if db_res.status_code == 200:
                    root_title = extract_notion_title(db_res.json())
                else:
                    return {
                        "ok": False,
                        "error": f"Could not access Notion page {clean_id} (status {meta_res.status_code}).",
                        "subpages": [],
                    }
            _walk(client, clean_id, root_title, depth=1)

        return {
            "ok": True,
            "page_id": clean_id,
            "title": root_title,
            "count": len(subpages),
            "subpages": subpages,
        }

    @classmethod
    def read_page_content(
        cls,
        token: str,
        page_id: str,
        max_blocks: int = 50,
        include_subpages: bool = False,
        max_subpages: int = 5,
    ) -> Dict[str, Any]:
        """
        Reads title, metadata, text blocks, and child pages/databases of a Notion page or Wiki.
        When `include_subpages=True`, also reads text excerpts from up to `max_subpages` child pages.
        """
        headers = cls._headers(token)
        clean_id = (page_id or "").strip()
        if not clean_id:
            return {"ok": False, "error": "Missing page_id."}

        with httpx.Client(timeout=20.0) as client:
            meta_res = client.get(
                f"{NOTION_BASE_URL}/pages/{clean_id}", headers=headers
            )
            title = ""
            url = ""
            if meta_res.status_code == 200:
                meta = meta_res.json()
                title = extract_notion_title(meta)
                url = meta.get("url", "")
            else:
                db_res = client.get(
                    f"{NOTION_BASE_URL}/databases/{clean_id}", headers=headers
                )
                if db_res.status_code == 200:
                    db_meta = db_res.json()
                    title = extract_notion_title(db_meta)
                    url = db_meta.get("url", "")
                    # Query up to 20 rows of the database
                    q_res = client.post(
                        f"{NOTION_BASE_URL}/databases/{clean_id}/query",
                        headers=headers,
                        json={"page_size": 20},
                    )
                    rows = []
                    if q_res.status_code == 200:
                        for row in q_res.json().get("results") or []:
                            rows.append(
                                {
                                    "id": row.get("id"),
                                    "title": extract_notion_title(row),
                                    "url": row.get("url", ""),
                                }
                            )
                    text_parts = [f"- {r['title']} (id: {r['id']})" for r in rows]
                    if include_subpages and rows:
                        for row in rows[: max(1, min(max_subpages, 6))]:
                            sub_lines = cls._extract_block_lines(
                                client, headers, str(row["id"]), max_blocks=20
                            )
                            if sub_lines:
                                text_parts.append(
                                    f"\n### Subpage: {row['title']}\n"
                                    + "\n".join(sub_lines)[:700]
                                )
                    full_db_text = "\n".join(text_parts).strip()
                    if len(full_db_text) > 4500:
                        full_db_text = full_db_text[:4497] + "..."
                    return {
                        "ok": True,
                        "type": "database",
                        "page_id": clean_id,
                        "title": title,
                        "url": url,
                        "rows": rows,
                        "child_pages": [
                            {"id": str(r["id"]), "title": r["title"], "type": "page"}
                            for r in rows
                        ],
                        "text": full_db_text or "(Empty database)",
                    }
                return {
                    "ok": False,
                    "error": f"Could not access Notion item {clean_id} (status {meta_res.status_code}).",
                }

            child_pages: List[Dict[str, str]] = []
            lines = cls._extract_block_lines(
                client,
                headers,
                clean_id,
                max_blocks=max_blocks,
                child_pages=child_pages,
                nest_depth=0,
            )

            subpages_read = 0
            if include_subpages and child_pages:
                for cp in child_pages[: max(1, min(max_subpages, 6))]:
                    cp_id = cp.get("id", "")
                    if not cp_id:
                        continue
                    nested_children: List[Dict[str, str]] = []
                    if cp.get("type") == "database":
                        q_res = client.post(
                            f"{NOTION_BASE_URL}/databases/{cp_id}/query",
                            headers=headers,
                            json={"page_size": 10},
                        )
                        if q_res.status_code == 200:
                            sub_rows = [
                                extract_notion_title(r)
                                for r in (q_res.json().get("results") or [])
                            ]
                            if sub_rows:
                                lines.append(
                                    f"\n### Sub-Database: {cp['title']}\n"
                                    + "\n".join(f"- {sr}" for sr in sub_rows)
                                )
                                subpages_read += 1
                    else:
                        sub_lines = cls._extract_block_lines(
                            client,
                            headers,
                            cp_id,
                            max_blocks=25,
                            child_pages=nested_children,
                            nest_depth=0,
                        )
                        if sub_lines:
                            lines.append(
                                f"\n### Subpage: {cp['title']} (id: {cp_id})\n"
                                + "\n".join(sub_lines)[:800]
                            )
                            subpages_read += 1

            full_text = "\n".join(lines).strip()
            if len(full_text) > 4500:
                full_text = full_text[:4497] + "..."

            return {
                "ok": True,
                "type": "page",
                "page_id": clean_id,
                "title": title,
                "url": url,
                "child_pages": child_pages,
                "subpages_read": subpages_read,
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
            return {
                "ok": False,
                "error": "No parent_page_id available. Please set a Default Parent Page or specify a target Notion page.",
            }

        blocks = markdown_to_notion_blocks(markdown_content)

        if parent_type == "database_id":
            # Look up the title property name on the target database
            title_prop_name = "Name"
            try:
                with httpx.Client(timeout=10.0) as client:
                    db_r = client.get(
                        f"{NOTION_BASE_URL}/databases/{clean_parent}", headers=headers
                    )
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
    def append_blocks(
        cls, token: str, page_id: str, markdown_content: str
    ) -> Dict[str, Any]:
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

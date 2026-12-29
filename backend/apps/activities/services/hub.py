import logging
import os
from collections import defaultdict
from datetime import datetime
from typing import Any, Optional
from django.conf import settings
from django.contrib.auth import get_user_model
from shared.exceptions import DomainHttpError as HttpError

from ..models import PremiumContent

User = get_user_model()
logger = logging.getLogger(__name__)


class HubService:
    @staticmethod
    def list_materials(user: Optional[User], category: str = None) -> list[dict]:
        from shared.cache import (
            get_cache_version,
            make_cache_segment,
            sync_cache_get,
            sync_cache_set,
        )

        ver = get_cache_version("public_hub_materials_ver")
        uname_seg = make_cache_segment(
            getattr(user, "username", None) if isinstance(user, User) else None, "anon"
        )
        role_seg = make_cache_segment(
            getattr(user, "role", None) if isinstance(user, User) else None, "guest"
        )
        cat_seg = make_cache_segment(category, "all")
        cache_key = f"public_hub_v{ver}_{role_seg}_{uname_seg}_{cat_seg}"
        cached = sync_cache_get(cache_key)
        if isinstance(cached, list):
            return cached

        qs = PremiumContent.objects.filter(is_active=True)
        if category:
            qs = qs.filter(category__iexact=category)

        can_access_all = False
        purchased_ids = set()

        is_student = False
        from shared.app_config import is_staff_user

        if user and isinstance(user, User):
            role = str(getattr(user, "role", "") or "").lower()
            if role in ("student", "aluno"):
                is_student = True
            if is_staff_user(user):
                can_access_all = True
                is_student = True

            if not can_access_all:
                try:
                    from apps.payments.models import PremiumPurchase, Order

                    purchased_ids.update(
                        str(cid)
                        for cid in PremiumPurchase.objects.filter(
                            username=user.username,
                            status__in=["confirmed", "completed", "paid", "approved"],
                        ).values_list("content_id", flat=True)
                    )
                    confirmed_orders = Order.objects.filter(
                        username=user.username,
                        status__in=["confirmed", "paid", "approved"],
                    ).values_list("id", flat=True)
                    if confirmed_orders:
                        from django.db import connection

                        with connection.cursor() as cursor:
                            cursor.execute(
                                "SELECT content_id FROM order_items WHERE order_id = ANY(%s)",
                                [list(confirmed_orders)],
                            )
                            purchased_ids.update(
                                str(row[0]) for row in cursor.fetchall()
                            )
                except Exception as e:
                    logger.warning(
                        f"[Hub] Erro ao buscar compras do usuário {user.username}: {e}"
                    )

        base_url = (
            (getattr(settings, "API_URL", "") or os.getenv("API_URL", ""))
            .strip()
            .rstrip("/")
        )

        results = []
        for m in qs:
            thumb = m.thumbnail_url or ""
            if thumb and not thumb.startswith("http"):
                thumb = f"{base_url}/activities/hub/{m.id}/pages/0"
            elif not thumb and m.is_secure:
                thumb = f"{base_url}/activities/hub/{m.id}/pages/0"

            p_student = float(
                m.price_students if m.price_students is not None else (m.price or 0.0)
            )
            p_buyer = float(
                m.price_buyers if m.price_buyers is not None else (m.price or 0.0)
            )
            # Para não aluno / visitante, o preço padrão é price_buyers (R$ 9,99 para Verb Tenses)
            effective_price = p_student if is_student else p_buyer

            results.append(
                {
                    "id": str(m.id),
                    "title": m.title,
                    "description": m.description or "",
                    "price": effective_price,
                    "price_students": p_student,
                    "price_buyers": p_buyer,
                    "type": m.type or "book",
                    "thumbnail_url": thumb or None,
                    "emoji": m.emoji or "📚",
                    "category": m.category or "materials",
                    "is_featured": m.is_featured,
                    "is_secure": m.is_secure,
                    "has_access": can_access_all
                    or (str(m.id) in purchased_ids)
                    or float(effective_price) == 0.0,
                }
            )
        sync_cache_set(cache_key, results, ttl=180)
        return results

    @staticmethod
    def get_content_access(user: Optional[User], content_id: str) -> dict:
        content_id = str(content_id)
        item = PremiumContent.objects.filter(id=content_id).first()
        if not item:
            raise HttpError(404, "Material não encontrado.")

        has_access = False
        if user and isinstance(user, User):
            from shared.app_config import is_staff_user

            if is_staff_user(user):
                has_access = True

            else:
                try:
                    from apps.payments.models import PremiumPurchase, Order

                    has_purchase = PremiumPurchase.objects.filter(
                        username=user.username,
                        content_id=content_id,
                        status__in=["confirmed", "completed", "paid", "approved"],
                    ).exists()
                    has_order = False
                    confirmed_orders = Order.objects.filter(
                        username=user.username,
                        status__in=["confirmed", "paid", "approved"],
                    ).values_list("id", flat=True)
                    if confirmed_orders:
                        from django.db import connection

                        with connection.cursor() as cursor:
                            cursor.execute(
                                "SELECT 1 FROM order_items WHERE order_id = ANY(%s) AND content_id = %s LIMIT 1",
                                [list(confirmed_orders), content_id],
                            )
                            has_order = cursor.fetchone() is not None
                    has_access = has_purchase or has_order
                except Exception as e:
                    logger.warning(f"[Hub] Erro ao validar acesso: {e}")
        else:
            effective_price = float(
                item.price_buyers
                if item.price_buyers is not None
                else (item.price or 0.0)
            )
            if effective_price == 0.0:
                has_access = True

        if user and isinstance(user, User):
            role = str(getattr(user, "role", "") or "").lower()
            is_student_role = role in ("student", "aluno")
            effective_price = float(
                (
                    item.price_students
                    if item.price_students is not None
                    else (item.price or 0.0)
                )
                if is_student_role
                else (
                    item.price_buyers
                    if item.price_buyers is not None
                    else (item.price or 0.0)
                )
            )
            if effective_price == 0.0:
                has_access = True

        if not has_access and effective_price > 0:
            raise HttpError(
                403, "Acesso bloqueado. Adquira o material no Hub ou assine o plano."
            )

        # 1. Checa se o material é do tipo documento seguro com páginas
        from apps.activities.services.secure_documents import get_client
        import json

        secure_pages = []
        raw_pages = getattr(item, "secure_pages", None)
        if not raw_pages:
            try:
                from django.db import connection

                with connection.cursor() as cursor:
                    cursor.execute(
                        "SELECT secure_pages, processing_status FROM premium_content WHERE id = %s",
                        [content_id],
                    )
                    row = cursor.fetchone()
                    if row and row[0]:
                        raw_pages = row[0]
            except Exception as e:
                logger.warning(f"[Hub] Erro ao buscar secure_pages: {e}")

        if raw_pages:
            if isinstance(raw_pages, str):
                try:
                    secure_pages = json.loads(raw_pages)
                except Exception:
                    secure_pages = []
            elif isinstance(raw_pages, list):
                secure_pages = list(raw_pages)

        # 1.1 Verificação de integridade do cache local de páginas em disco
        media_root = getattr(settings, "MEDIA_ROOT", "/app/media")
        local_dir = os.path.join(media_root, "hub_pages", content_id)
        local_has_pages = False
        if os.path.exists(local_dir):
            try:
                local_has_pages = any(
                    f.startswith("page_") and f.endswith(".webp")
                    for f in os.listdir(local_dir)
                )
            except Exception:
                local_has_pages = False

        # Auto-sync sob demanda: se o material é seguro ou possui content_source e não há páginas geradas / salvas em disco
        has_remote_pages = bool(
            secure_pages
            and any(isinstance(p, str) and p.startswith("http") for p in secure_pages)
        )
        needs_source_sync = (not secure_pages) or (
            not has_remote_pages and not local_has_pages
        )
        if needs_source_sync and (
            item.content_source or getattr(item, "is_secure", False)
        ):
            try:
                from apps.activities.tasks import sync_material_pages, is_sync_running

                if not is_sync_running(content_id):
                    logger.info(
                        f"[Hub] Auto-sincronizando sob demanda o material '{item.title}' ({content_id})..."
                    )
                    if secure_pages:
                        # Quantidade de páginas já conhecida: aquece o cache local em background.
                        import threading

                        threading.Thread(
                            target=sync_material_pages, args=(item,), daemon=True
                        ).start()
                    else:
                        sync_material_pages(item, force=False)
            except Exception as sync_err:
                logger.warning(
                    f"[Hub] Erro na auto-sincronização do material {content_id}: {sync_err}"
                )

        external_links = []
        if (
            secure_pages
            and isinstance(secure_pages[-1], str)
            and secure_pages[-1].startswith('{"external_links"')
        ):
            try:
                meta = json.loads(secure_pages.pop())
                external_links = meta.get("external_links", [])
            except Exception:
                pass

        if secure_pages:
            base_url = (
                (getattr(settings, "API_URL", "") or os.getenv("API_URL", ""))
                .strip()
                .rstrip("/")
            )
            token_param = ""
            if user:
                from apps.authentication.security import create_hub_page_token

                user_email = getattr(user, "email", "") or getattr(user, "username", "")
                page_token = create_hub_page_token(
                    username=user.username,
                    content_id=content_id,
                    email=user_email,
                    expires_minutes=120,
                )
                token_param = f"?token={page_token}"
            page_urls = [
                f"{base_url}/activities/hub/{content_id}/pages/{i}{token_param}"
                for i in range(len(secure_pages))
            ]
            return {
                "type": "secure_images",
                "pages": page_urls,
                "total_pages": len(page_urls),
                "is_secure_viewer": True,
                "title": item.title,
                "external_links": external_links,
                "has_access": True,
                "processing_status": getattr(item, "processing_status", "ready"),
            }

        # Se ainda está processando conversão de páginas em background
        if (
            getattr(item, "is_secure", False)
            and getattr(item, "processing_status", "") == "processing"
        ):
            return {
                "type": "secure_images",
                "pages": [],
                "total_pages": 0,
                "is_secure_viewer": True,
                "title": item.title,
                "external_links": [],
                "has_access": True,
                "processing_status": "processing",
            }

        # 2. Se for arquivo direto (PPTX, PDF no Storage)
        source = item.content_source or item.preview_path or ""
        if source and not source.startswith("http"):
            try:
                db = get_client()
                res = db.storage.from_("module-files").create_signed_url(source, 3600)
                if res and isinstance(res, dict) and res.get("signedURL"):
                    source = res["signedURL"]
            except Exception as e:
                logger.warning(f"[Hub] Erro ao gerar signed URL para {source}: {e}")

        return {
            "url": source,
            "type": "direct",
            "title": item.title,
            "has_access": True,
            "is_secure_viewer": False,
            "is_secure": bool(item.is_secure),
        }

    @classmethod
    def process_checkout(cls, user: Optional[User], payload: dict) -> dict:
        content_id = payload.get("content_id")
        item = PremiumContent.objects.filter(id=content_id).first()
        if not item:
            raise HttpError(404, "Material não encontrado.")

        clean_email = (
            (payload.get("email") or getattr(user, "email", "") or "").strip().lower()
        )
        clean_name = (payload.get("name") or getattr(user, "name", "") or "").strip()
        raw_doc = "".join(
            filter(
                str.isdigit,
                str(
                    payload.get("cpf")
                    or getattr(user, "cpf", "")
                    or getattr(user, "cpf_cnpj", "")
                    or ""
                ),
            )
        )
        billing_type = str(payload.get("billingType") or "PIX").upper()

        is_authenticated_caller = bool(user and isinstance(user, User))
        created_new_guest = False
        if is_authenticated_caller:
            target_user = user
        else:
            target_user = User.objects.filter(email__iexact=clean_email).first()
            if not target_user:
                base_username = clean_email.split("@")[0] if clean_email else "buyer"
                username = f"hub_{base_username}_{datetime.now().strftime('%H%M%S')}"
                target_user = User.objects.create(
                    username=username,
                    name=clean_name or username,
                    email=clean_email,
                    role="buyer",
                    cpf=raw_doc,
                    cpf_cnpj=raw_doc,
                )
                created_new_guest = True

        role = getattr(target_user, "role", "buyer")
        if role != "buyer":
            price = float(item.price_students or item.price or 0.0)
        else:
            price = float(item.price_buyers or item.price or 0.0)

        if price <= 0:
            raise HttpError(400, "Material sem preço configurado para compra.")

        from apps.payments.services import MercadoPagoService
        import uuid

        if billing_type == "PIX":
            pix_in = {
                "amount": price,
                "description": f"Material Hub: {item.title}",
                "target_id": str(item.id),
                "target_type": "hub",
            }
            pix_res = MercadoPagoService.create_pix_payment(target_user, pix_in)

            from apps.payments.models import Order
            from django.db import connection

            order_obj = Order.objects.create(
                username=target_user.username,
                total_amount=price,
                status="pending",
                payment_method="PIX",
                asaas_id=str(pix_res["payment_id"]),
            )
            order_id = order_obj.id
            try:
                from datetime import timezone as _tz

                with connection.cursor() as cursor:
                    cursor.execute(
                        "INSERT INTO order_items (id, order_id, content_id, price, created_at) VALUES (%s, %s, %s, %s, %s)",
                        [uuid.uuid4(), order_id, item.id, price, datetime.now(_tz.utc)],
                    )
            except Exception as item_err:
                logger.debug(f"[Hub] order_items insert skipped: {item_err}")

            # Segurança: só emite JWT se o caller já estava autenticado OU acabou de criar conta guest nova.
            # NUNCA emite JWT para conta pré-existente em checkout não autenticado (previne Account Takeover).
            access_token_val = None
            user_data = None
            if is_authenticated_caller or created_new_guest:
                from apps.authentication.services import AuthService

                token_res = AuthService.build_token_response(target_user)
                access_token_val = token_res["access_token"]
                user_data = {
                    "id": str(target_user.id),
                    "username": target_user.username,
                    "email": target_user.email or "",
                    "name": target_user.name or target_user.username,
                    "role": target_user.role or "buyer",
                    "level": getattr(target_user, "level", "beginner"),
                }

            return {
                "orderId": str(order_id),
                "paymentId": str(pix_res["payment_id"]),
                "invoiceUrl": pix_res.get("ticket_url"),
                "pix": {
                    "qrCode": pix_res.get("qr_code_base64")
                    or pix_res.get("qr_code", ""),
                    "copyPaste": pix_res.get("qr_code", ""),
                },
                "username": (
                    target_user.username
                    if (is_authenticated_caller or created_new_guest)
                    else None
                ),
                "password": None,
                "token": access_token_val,
                "access_token": access_token_val,
                "user": user_data,
                "requires_login": not (is_authenticated_caller or created_new_guest),
            }
        else:
            pref_in = {
                "amount": price,
                "title": f"Material Hub: {item.title}",
                "target_id": str(item.id),
                "target_type": "hub",
            }
            pref_res = MercadoPagoService.create_preference(target_user, pref_in)

            order_id = uuid.uuid4()
            from django.db import connection

            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO orders (id, username, total_amount, status, payment_method, asaas_id, created_at) VALUES (%s, %s, %s, %s, %s, %s, NOW())",
                    [
                        order_id,
                        target_user.username,
                        price,
                        "pending",
                        "DEBIT_CARD",
                        pref_res["preference_id"],
                    ],
                )
                cursor.execute(
                    "INSERT INTO order_items (id, order_id, content_id, price, created_at) VALUES (%s, %s, %s, %s, NOW())",
                    [uuid.uuid4(), order_id, item.id, price],
                )

            access_token_val = None
            user_data = None
            if is_authenticated_caller or created_new_guest:
                from apps.authentication.services import AuthService

                token_res = AuthService.build_token_response(target_user)
                access_token_val = token_res["access_token"]
                user_data = {
                    "id": str(target_user.id),
                    "username": target_user.username,
                    "email": target_user.email or "",
                    "name": target_user.name or target_user.username,
                    "role": target_user.role or "buyer",
                    "level": getattr(target_user, "level", "beginner"),
                }

            return {
                "orderId": str(order_id),
                "paymentId": str(pref_res["preference_id"]),
                "invoiceUrl": pref_res.get("init_point")
                or pref_res.get("sandbox_init_point"),
                "pix": None,
                "username": (
                    target_user.username
                    if (is_authenticated_caller or created_new_guest)
                    else None
                ),
                "password": None,
                "token": access_token_val,
                "access_token": access_token_val,
                "user": user_data,
                "requires_login": not (is_authenticated_caller or created_new_guest),
            }

    @classmethod
    def cancel_checkout(cls, user: User, payment_id: str) -> dict:
        from django.db import connection

        payment_id = str(payment_id).strip()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT username, status FROM orders WHERE asaas_id = %s LIMIT 1",
                [payment_id],
            )
            order_row = cursor.fetchone()

        if not order_row:
            raise HttpError(404, "Pedido não encontrado.")

        order_username, order_status = order_row[0], order_row[1]
        is_owner = bool(
            user and hasattr(user, "username") and user.username == order_username
        )
        is_staff = getattr(user, "is_teacher", False) or getattr(
            user, "is_staff", False
        )

        if not is_owner and not is_staff:
            raise HttpError(403, "Acesso não autorizado para cancelar este pedido.")

        if order_status == "confirmed":
            raise HttpError(
                400, "Não é possível cancelar um pedido já aprovado e confirmado."
            )

        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE orders SET status = 'cancelled' WHERE asaas_id = %s AND status != 'confirmed'",
                [payment_id],
            )
        return {"ok": True, "message": "Pedido cancelado com sucesso."}

    @classmethod
    def get_checkout_status(cls, payment_id: str) -> dict:
        from apps.payments.services import MercadoPagoService
        import uuid

        status_res = MercadoPagoService.get_payment_status(payment_id)
        if status_res["is_approved"]:
            from django.db import connection

            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE orders SET status = 'confirmed', confirmed_at = NOW() WHERE asaas_id = %s",
                    [payment_id],
                )
                cursor.execute(
                    "SELECT username, id FROM orders WHERE asaas_id = %s LIMIT 1",
                    [payment_id],
                )
                row = cursor.fetchone()
                if row:
                    uname, o_id = row
                    cursor.execute(
                        "SELECT content_id FROM order_items WHERE order_id = %s", [o_id]
                    )
                    for i_row in cursor.fetchall():
                        cid = i_row[0]
                        cursor.execute(
                            "INSERT INTO premium_purchases (id, username, content_id, status, asaas_payment_id, created_at) VALUES (%s, %s, %s, %s, %s, NOW()) ON CONFLICT DO NOTHING",
                            [uuid.uuid4(), uname, cid, "confirmed", payment_id],
                        )
        return {
            "status": (
                "confirmed" if status_res["is_approved"] else status_res["status"]
            ),
            "is_approved": status_res["is_approved"],
            "paymentId": payment_id,
        }

    @staticmethod
    def get_user_orders(user: Any) -> list[dict]:
        if not user or not hasattr(user, "username"):
            return []
        try:
            from apps.payments.models import Order
            from django.db import connection

            orders = Order.objects.filter(username=user.username).order_by(
                "-created_at"
            )
            if not orders.exists():
                return []

            order_ids = [o.id for o in orders]
            items_by_order = defaultdict(list)
            content_titles = dict(PremiumContent.objects.values_list("id", "title"))

            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT order_id, content_id, price FROM order_items WHERE order_id = ANY(%s)",
                    [order_ids],
                )
                for o_id, c_id, price in cursor.fetchall():
                    title = content_titles.get(c_id, "Digital Material")
                    items_by_order[str(o_id)].append(
                        {
                            "content_id": str(c_id),
                            "price": float(price or 0.0),
                            "title": title,
                        }
                    )

            res = []
            for o in orders:
                res.append(
                    {
                        "id": str(o.id),
                        "status": o.status,
                        "total_amount": float(o.total_amount or 0.0),
                        "payment_method": o.payment_method or "pix",
                        "created_at": (
                            o.created_at.isoformat() if o.created_at else None
                        ),
                        "items": items_by_order.get(str(o.id), []),
                    }
                )
            return res
        except Exception as e:
            logger.warning(
                f"[Hub] Erro ao buscar pedidos do usuário {getattr(user, 'username', '')}: {e}"
            )
            return []

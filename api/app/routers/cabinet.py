from __future__ import annotations

import logging

import mimetypes
from typing import Annotated, Literal
from urllib.parse import quote

from html import escape

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.models.cabinet import (
    DealClaimStatusUpdate,
    deal_has_arrived,
    STAGE_KEYS,
    ClientAccountCreatedOut,
    ClientManagerUpdate,
    ClientNameUpdate,
    CreateClientAccountPayload,
    DealCreate,
    DealMediaFromUrl,
    DealMediaOut,
    DealOut,
    DealUpdate,
    DismantleCellOut,
    DismantleCellPatch,
    DismantleMapOut,
    DismantleMapSourceOut,
    DismantleMapCopyIn,
    DismantleMetaPatch,
    FavoriteCreate,
    FavoriteLotOut,
    PaymentStageUpdate,
    ResetClientPasswordPayload,
    UserCredentialsUpdate,
    StageKey,
    StageUpdate,
    UserOut,
    UserRoleUpdate,
)
from app.services.auth_deps import (
    get_current_user,
    get_optional_user,
    is_limited_manager,
    require_admin_or_key,
    require_owner_admin_or_key,
)
from app.services.cabinet_store import ClientManagerConflictError, DismantleCopyConflictError, cabinet_store
from app.services.dismantle_xlsx import build_dismantle_xlsx
from app.data.store import lot_store

logger = logging.getLogger("mg.cabinet")

router = APIRouter(tags=["cabinet"])


def _require_deal_access(deal_id: int, user: UserOut, *, read_only: bool = False) -> DealOut:
    """Клиент — свою сделку, админ — любую. Менеджер читает любую (клиенты общие),
    а менять может только сделки своих клиентов."""
    deal = cabinet_store.get_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail="Deal not found")
    owner = cabinet_store.get_deal_owner_id(deal_id)
    if read_only and user.is_manager:
        return deal
    if owner != user.id and not user.is_admin:
        if not user.is_manager or not cabinet_store.manager_owns_deal(
            manager_id=user.id, deal_id=deal_id
        ):
            raise HTTPException(status_code=403, detail="Not your deal")
    return deal


def _require_managed_deal(deal_id: int, actor: UserOut) -> None:
    """Admins and the API key reach any deal, a manager only own ones."""
    if is_limited_manager(actor) and not cabinet_store.manager_owns_deal(
        manager_id=actor.id, deal_id=deal_id
    ):
        raise HTTPException(status_code=403, detail="Not your deal")


# Всё остальное в сделке меняет только администратор.
_MANAGER_DEAL_FIELDS = {
    "purchase_date",
    "car_status",
    "tracking_url",
    "dismantle_photos_url",
    "dismantle_yard",
    "payment_stage1_due",
    "payment_stage2_due",
    # Характеристики лота (цвет, двигатель, …) — они же в шапке бланка разборки.
    "specs",
}


def _is_staff(user: UserOut) -> bool:
    return bool(user.is_admin or user.is_manager)


@router.get("/me", response_model=UserOut)
def me(user: Annotated[UserOut, Depends(get_current_user)]) -> UserOut:
    return user


@router.get("/me/deals", response_model=list[DealOut])
def my_deals(user: Annotated[UserOut, Depends(get_current_user)]) -> list[DealOut]:
    return cabinet_store.list_deals_for_user(user.id)


@router.get("/me/deals/{deal_id}", response_model=DealOut)
def my_deal(
    deal_id: int,
    user: Annotated[UserOut, Depends(get_current_user)],
) -> DealOut:
    return _require_deal_access(deal_id, user, read_only=True)


CLAIM_TEXT_MAX = 2000
CLAIM_PHOTOS_MAX = 10
CLAIM_PHOTO_MAX_BYTES = 15 * 1024 * 1024


@router.post("/me/deals/{deal_id}/claims", response_model=DealOut)
async def create_my_deal_claim(
    deal_id: int,
    background_tasks: BackgroundTasks,
    user: Annotated[UserOut, Depends(get_current_user)],
    text: str = Form(...),
    files: list[UploadFile] = File(default=[]),
) -> DealOut:
    """После получения машины клиент сообщает, что не доехало или потерялось."""
    deal = _require_deal_access(deal_id, user)
    if not deal_has_arrived(deal):
        raise HTTPException(status_code=409, detail="Заметку можно оставить после получения машины")
    note = text.strip()
    if not note:
        raise HTTPException(status_code=422, detail="Опишите, что не доехало или потерялось")
    if len(note) > CLAIM_TEXT_MAX:
        raise HTTPException(status_code=422, detail=f"Не больше {CLAIM_TEXT_MAX} символов")
    if len(files) > CLAIM_PHOTOS_MAX:
        raise HTTPException(status_code=422, detail=f"Не больше {CLAIM_PHOTOS_MAX} фото")
    photos: list[tuple[bytes, str, str]] = []
    for file in files:
        content_type = (file.content_type or "").lower()
        if not content_type.startswith("image/"):
            raise HTTPException(status_code=422, detail="Можно прикрепить только фото")
        content = await file.read()
        if not content:
            continue
        if len(content) > CLAIM_PHOTO_MAX_BYTES:
            raise HTTPException(status_code=413, detail="Фото больше 15 МБ")
        photos.append((content, file.filename or "photo.jpg", content_type))
    updated = cabinet_store.create_claim(
        deal_id=deal_id, user_id=user.id, text=note, photos=photos
    )
    manager_chat = cabinet_store.get_deal_manager_telegram_id(deal_id)
    if manager_chat:
        from app.services.telegram_notify import send_telegram_message

        background_tasks.add_task(
            send_telegram_message,
            manager_chat,
            f"Заметка клиента по сделке #{deal_id} «{escape(deal.title)}» "
            f"({len(photos)} фото):\n{escape(note)}",
        )
    return updated


@router.get("/me/deals/{deal_id}/dismantle-map", response_model=DismantleMapOut)
def my_dismantle_map(
    deal_id: int,
    user: Annotated[UserOut, Depends(get_current_user)],
) -> DismantleMapOut:
    deal = _require_deal_access(deal_id, user, read_only=True)
    if deal.origin_point != "dismantle":
        raise HTTPException(status_code=404, detail="Dismantle map only for kits")
    out = cabinet_store.get_dismantle_map(deal_id)
    if not out:
        raise HTTPException(status_code=404, detail="Deal not found")
    return out


@router.get("/me/deals/{deal_id}/dismantle-map/sources", response_model=list[DismantleMapSourceOut])
def my_dismantle_map_sources(deal_id: int, user: Annotated[UserOut, Depends(get_current_user)]) -> list[DismantleMapSourceOut]:
    _require_deal_access(deal_id, user)
    try:
        return cabinet_store.list_dismantle_map_sources(deal_id, actor=user)
    except KeyError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@router.post("/me/deals/{deal_id}/dismantle-map/copy", response_model=DismantleMapOut)
def copy_my_dismantle_map(deal_id: int, body: DismantleMapCopyIn, user: Annotated[UserOut, Depends(get_current_user)]) -> DismantleMapOut:
    _require_deal_access(deal_id, user)
    try:
        return cabinet_store.copy_dismantle_map(deal_id, body.source_deal_id, actor=user)
    except KeyError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, detail=str(exc)) from exc
    except DismantleCopyConflictError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc


@router.get("/me/deals/{deal_id}/dismantle-map.xlsx")
def my_dismantle_map_xlsx(
    deal_id: int,
    user: Annotated[UserOut, Depends(get_current_user)],
) -> Response:
    deal = _require_deal_access(deal_id, user, read_only=True)
    if deal.origin_point != "dismantle":
        raise HTTPException(status_code=404, detail="Dismantle map only for kits")
    out = cabinet_store.get_dismantle_map(deal_id)
    if not out:
        raise HTTPException(status_code=404, detail="Deal not found")
    payload = build_dismantle_xlsx(out)
    label = (out.vehicle_label or deal.title or f"deal-{deal_id}").strip()
    # HTTP headers are latin-1. Cyrillic in the deal title used to crash this
    # endpoint with UnicodeEncodeError → API 500.
    ascii_safe = "".join(
        ch if ("A" <= ch <= "Z") or ("a" <= ch <= "z") or ("0" <= ch <= "9") or ch in "-_"
        else "_"
        for ch in label.replace(" ", "_")
    )
    while "__" in ascii_safe:
        ascii_safe = ascii_safe.replace("__", "_")
    ascii_safe = ascii_safe.strip("_")[:60] or f"deal-{deal_id}"
    filename = f"karta_razbora_{ascii_safe}.xlsx"
    utf_name = quote(f"karta_razbora_{label[:60]}.xlsx".replace('"', "").replace("\n", " "))
    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{filename}"; filename*=UTF-8\'\'{utf_name}'
            ),
        },
    )


@router.patch("/me/deals/{deal_id}/dismantle-map", response_model=DismantleMapOut)
async def patch_my_dismantle_meta(
    deal_id: int,
    body: DismantleMetaPatch,
    user: Annotated[UserOut, Depends(get_current_user)],
) -> DismantleMapOut:
    deal = _require_deal_access(deal_id, user)
    if deal.origin_point != "dismantle":
        raise HTTPException(status_code=404, detail="Dismantle map only for kits")
    was_completed = cabinet_store.was_dismantle_completed(deal_id)
    staff = _is_staff(user)
    if body.yard_code is not None and not staff:
        raise HTTPException(status_code=403, detail="yard_code_manager_only")
    try:
        out = cabinet_store.patch_dismantle_meta(
            deal_id, body, allow_unlock=staff
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Deal not found") from exc
    except ValueError as exc:
        if str(exc) == "map_locked_contact_manager":
            raise HTTPException(
                status_code=403,
                detail="map_locked_contact_manager",
            ) from exc
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Client marked map as filled → notify assigning manager in Telegram
    if body.completed is True and not was_completed and out.completed:
        from app.services.telegram_notify import notify_dismantle_map_completed

        manager_tg = (
            deal.manager_telegram_id
            or cabinet_store.get_deal_manager_telegram_id(deal_id)
        )
        await notify_dismantle_map_completed(
            manager_telegram_id=manager_tg,
            deal_id=deal.id,
            title=deal.title,
            vehicle_label=out.vehicle_label,
            client_name=deal.client_name or user.first_name,
            client_telegram_id=deal.client_telegram_id or user.telegram_id,
            client_username=deal.client_username or user.username,
        )
        # …and by SMS when the assigned manager has a phone (Telegram alone otherwise).
        await _sms_manager_map_completed(
            deal=deal,
            car=out.vehicle_label or deal.title,
            client=deal.client_name or user.first_name,
        )
    return out


async def _sms_manager_map_completed(*, deal: DealOut, car: str, client: str) -> None:
    """SMS the deal's manager that the client filled the dismantle map.

    Never raises — a failed SMS must not break the client's save. Every attempt
    (sent / skipped / failed) lands in the logistics SMS journal.
    """
    from app.services.logistics_store import logistics_store
    from app.services.sms_by import (
        format_map_completed_message,
        human_error,
        notify_manager_map_completed,
    )

    try:
        manager = (
            cabinet_store.get_user_by_id(int(deal.manager_user_id))
            if deal.manager_user_id
            else None
        )
        phone = (manager.phone if manager else "") or ""
        manager_name = (
            " ".join(p for p in [manager.first_name, manager.last_name] if p).strip()
            if manager
            else ""
        )
        message = format_map_completed_message(car=car, client=client, deal_id=deal.id)
        log_id = logistics_store.log_sms(
            container_id=None,
            container_code="Карта разбора",
            stage="dismantle_map",
            deal_ids=[deal.id],
            cars=car,
            client_name=manager_name or "Менеджер не назначен",
            phone=phone,
            message=message if phone else "",
            status="queued" if phone else "skipped",
            error="" if phone else "У менеджера нет телефона, уведомление только в Telegram",
        )
        if not phone:
            return
        result = await notify_manager_map_completed(
            phone=phone, car=car, client=client, deal_id=deal.id
        )
        logistics_store.mark_sms_result(
            log_id,
            ok=result.ok,
            skipped=result.skipped,
            sms_id=result.sms_id,
            error=human_error(result.error or ""),
        )
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("map completed SMS to manager failed deal=%s: %s", deal.id, exc)


@router.patch(
    "/me/deals/{deal_id}/dismantle-map/cells/{item_key}",
    response_model=DismantleCellOut,
)
def patch_my_dismantle_cell(
    deal_id: int,
    item_key: str,
    body: DismantleCellPatch,
    user: Annotated[UserOut, Depends(get_current_user)],
) -> DismantleCellOut:
    _require_deal_access(deal_id, user)
    try:
        return cabinet_store.patch_dismantle_cell(
            deal_id,
            item_key,
            body,
            allow_when_completed=_is_staff(user),
        )
    except KeyError as exc:
        detail = "Item not found" if "item" in str(exc) else "Deal not found"
        raise HTTPException(status_code=404, detail=detail) from exc
    except ValueError as exc:
        if str(exc) == "map_locked_contact_manager":
            raise HTTPException(
                status_code=403,
                detail="map_locked_contact_manager",
            ) from exc
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _resolve_lot_id(raw: str) -> str | None:
    value = (raw or "").strip()
    if not value:
        return None
    lot = lot_store.get_by_id(value) or lot_store.get_by_slug(value)
    return lot.id if lot else None


def _favorite_out(lot_id: str, created_at: str) -> FavoriteLotOut | None:
    lot = lot_store.get_by_id(lot_id)
    if not lot:
        return None
    return FavoriteLotOut(
        lot_id=lot.id,
        slug=lot.slug,
        title=f"{lot.year} {lot.make} {lot.model}".strip(),
        year=lot.year,
        make=lot.make,
        model=lot.model,
        image_url=lot.imageUrl or "",
        current_bid=float(lot.currentBid or 0),
        currency=lot.currency or "USD",
        auction_date=lot.auctionDate or "",
        region=lot.region or "",
        source=lot.source or "",
        created_at=created_at,
    )


@router.get("/favorites", response_model=list[FavoriteLotOut])
def list_favorites(user: Annotated[UserOut, Depends(get_current_user)]) -> list[FavoriteLotOut]:
    out: list[FavoriteLotOut] = []
    for lot_id, created_at in cabinet_store.list_favorite_ids(user.id):
        item = _favorite_out(lot_id, created_at)
        if item:
            out.append(item)
        else:
            # Drop stale refs silently
            cabinet_store.remove_favorite(user.id, lot_id)
    return out


@router.get("/favorites/ids")
def list_favorite_ids(user: Annotated[UserOut, Depends(get_current_user)]) -> dict[str, list[str]]:
    return {"ids": [lot_id for lot_id, _ in cabinet_store.list_favorite_ids(user.id)]}


@router.post("/favorites", response_model=FavoriteLotOut)
def add_favorite(
    body: FavoriteCreate,
    user: Annotated[UserOut, Depends(get_current_user)],
) -> FavoriteLotOut:
    lot_id = _resolve_lot_id(body.lot_id)
    if not lot_id:
        raise HTTPException(status_code=404, detail="Lot not found")
    cabinet_store.add_favorite(user.id, lot_id)
    item = _favorite_out(lot_id, "")
    if not item:
        raise HTTPException(status_code=404, detail="Lot not found")
    # refresh created_at from db
    for lid, created in cabinet_store.list_favorite_ids(user.id):
        if lid == lot_id:
            item.created_at = created
            break
    return item


@router.delete("/favorites/{lot_id}")
def remove_favorite(
    lot_id: str,
    user: Annotated[UserOut, Depends(get_current_user)],
) -> dict[str, bool]:
    resolved = _resolve_lot_id(lot_id) or lot_id.strip()
    ok = cabinet_store.remove_favorite(user.id, resolved)
    if not ok:
        # try raw id
        ok = cabinet_store.remove_favorite(user.id, lot_id.strip())
    if not ok:
        raise HTTPException(status_code=404, detail="Favorite not found")
    return {"deleted": True}


@router.get("/admin/users", response_model=list[UserOut])
def admin_list_users(
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
) -> list[UserOut]:
    # Клиенты общие: менеджер видит всех, «Мои клиенты» фильтруются на клиенте по manager_user_id.
    return cabinet_store.list_users()


@router.post("/admin/clients", response_model=ClientAccountCreatedOut)
async def admin_create_client_account(
    body: CreateClientAccountPayload,
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
) -> ClientAccountCreatedOut:
    """Manager creates a client cabinet login (phone = login)."""
    try:
        phone_norm = body.normalized_phone()
        user = cabinet_store.create_client_account(
            phone=phone_norm,
            password=body.password,
            first_name=body.first_name,
            last_name=body.last_name,
            # API-key actor имеет id=0 — не пишем фиктивного менеджера
            manager_user_id=actor.id if actor.id > 0 else None,
            # Аккаунт от менеджера — сервисные SMS по сделкам (карта разбора)
            consent_service=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        # sqlite unique / schema — понятное сообщение вместо сырого 500
        msg = str(exc).lower()
        if "unique" in msg or "constraint" in msg:
            raise HTTPException(
                status_code=422,
                detail="Клиент с таким телефоном уже есть",
            ) from exc
        raise
    phone = user.phone or phone_norm
    pwd = body.password.strip()
    # Всегда шлём SMS с логином, паролем и ссылкой (менеджер создал аккаунт)
    from app.services.sms_by import notify_client_credentials

    sms = await notify_client_credentials(phone=phone, password=pwd)
    return ClientAccountCreatedOut(
        user=user,
        phone=phone,
        login=phone,
        password=pwd,
        sms_sent=sms.ok,
        sms_skipped=sms.skipped,
        sms_error=sms.error if not sms.ok else "",
    )


@router.put("/admin/clients/{user_id}/manager", response_model=UserOut)
def admin_assign_client_manager(
    user_id: int,
    body: ClientManagerUpdate,
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
) -> UserOut:
    """Any manager can claim or transfer a client, including all their deals."""
    try:
        user = cabinet_store.assign_client_manager(
            user_id,
            manager_user_id=body.manager_user_id,
            expected_manager_user_id=body.expected_manager_user_id,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Клиент не найден") from exc
    except ClientManagerConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    logger.info(
        "client manager changed: client=%s from=%s to=%s by=%s",
        user_id, body.expected_manager_user_id, user.manager_user_id, actor.id,
    )
    return user


@router.patch("/admin/clients/{user_id}/name", response_model=UserOut)
def admin_rename_client(
    user_id: int,
    body: ClientNameUpdate,
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
) -> UserOut:
    try:
        return cabinet_store.rename_client(user_id, first_name=body.first_name, last_name=body.last_name, actor=actor)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Клиент не найден") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/admin/users/{user_id}")
def admin_delete_user(
    user_id: int,
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
) -> dict[str, bool]:
    """Удалить аккаунт без сделок. Админ — любой (кроме админов), менеджер — только своего клиента."""
    target = cabinet_store.get_user(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    if target.id == actor.id:
        raise HTTPException(status_code=422, detail="Нельзя удалить свой аккаунт")
    if target.is_admin:
        raise HTTPException(status_code=403, detail="Аккаунт администратора удалить нельзя")
    if not actor.is_admin:
        if target.is_manager or target.is_logist or not cabinet_store.manager_owns_client(
            manager_id=actor.id,
            client_user_id=user_id,
        ):
            raise HTTPException(status_code=403, detail="Можно удалить только своего клиента")
    try:
        cabinet_store.delete_user(user_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Пользователь не найден") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True}


@router.post("/admin/clients/{user_id}/password", response_model=ClientAccountCreatedOut)
async def admin_reset_client_password(
    user_id: int,
    body: ResetClientPasswordPayload,
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
) -> ClientAccountCreatedOut:
    """Manager sets a new password for a phone-login client they created (admin — любой)."""
    target = cabinet_store.get_user(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    if not actor.is_admin:
        if actor.id <= 0 or not cabinet_store.manager_owns_client(
            manager_id=actor.id,
            client_user_id=user_id,
        ):
            raise HTTPException(
                status_code=403,
                detail="Можно менять пароль только своим клиентам",
            )
    try:
        user = cabinet_store.set_client_password(user_id, body.password)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Пользователь не найден") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    pwd = body.password.strip()
    sms_sent = False
    sms_skipped = False
    sms_error = ""
    if body.send_sms and user.phone:
        from app.services.sms_by import notify_client_credentials

        sms = await notify_client_credentials(phone=user.phone, password=pwd)
        sms_sent = sms.ok
        sms_skipped = sms.skipped
        sms_error = sms.error if not sms.ok else ""
    return ClientAccountCreatedOut(
        user=user,
        phone=user.phone,
        login=user.phone,
        password=pwd,
        sms_sent=sms_sent,
        sms_skipped=sms_skipped,
        sms_error=sms_error,
    )


@router.put("/admin/users/{user_id}/credentials", response_model=UserOut)
def admin_set_user_credentials(
    user_id: int,
    body: UserCredentialsUpdate,
    actor: Annotated[UserOut, Depends(require_owner_admin_or_key)],
) -> UserOut:
    """Только администратор: сменить логин (телефон) и/или пароль любому пользователю."""
    try:
        user = cabinet_store.set_user_credentials(user_id, phone=body.phone, password=body.password)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Пользователь не найден") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    logger.info("credentials changed: user=%s by=%s phone=%s pwd=%s", user_id, actor.id,
                body.phone is not None, body.password is not None)
    return user


@router.patch("/admin/users/{user_id}", response_model=UserOut)
def admin_set_user_role(
    user_id: int,
    body: UserRoleUpdate,
    actor: Annotated[UserOut, Depends(require_owner_admin_or_key)],
) -> UserOut:
    """Only site owner admin (or INGEST key) assigns managers and logists."""
    if not actor.is_admin:
        raise HTTPException(status_code=403, detail="Назначать сотрудников может только администратор")
    if body.is_manager is None and body.is_logist is None:
        raise HTTPException(status_code=422, detail="Не указана роль")
    user = cabinet_store.set_user_roles(
        user_id, is_manager=body.is_manager, is_logist=body.is_logist
    )
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    return user


@router.get("/admin/deals", response_model=list[DealOut])
def admin_list_deals(
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
) -> list[DealOut]:
    # Сделки видны всем менеджерам; менять — только свои (_require_managed_deal).
    return cabinet_store.list_all_deals()


@router.delete("/admin/deals/{deal_id}", status_code=204)
def admin_delete_deal(
    deal_id: int,
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
) -> Response:
    try:
        cabinet_store.delete_deal(deal_id, actor=actor)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Автомобиль не найден") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=409, detail="Не удалось удалить файлы автомобиля. Попробуйте снова.") from exc
    return Response(status_code=204)


@router.post("/admin/deals", response_model=DealOut)
async def admin_create_deal(
    body: DealCreate,
    background_tasks: BackgroundTasks,
    admin: Annotated[UserOut, Depends(require_admin_or_key)],
) -> DealOut:
    if is_limited_manager(admin):
        client = cabinet_store.get_user_by_telegram_id(body.telegram_id)
        if client is None or client.manager_user_id != admin.id:
            raise HTTPException(status_code=403, detail="Добавлять сделки можно только своим клиентам")
        body = body.model_copy(update={"manager_user_id": admin.id})
    if not body.title.strip():
        raise HTTPException(status_code=422, detail="title required")
    if body.origin_region not in ("usa", "uk", "china", "korea"):
        raise HTTPException(status_code=422, detail="invalid origin_region")
    if body.kind == "kit" and body.origin_region != "uk" and not body.dismantle_yard:
        raise HTTPException(status_code=422, detail="Выберите разборку: New Jersey или Texas")
    try:
        deal = cabinet_store.create_deal(
            body,
            created_by_user_id=admin.id if admin.id else None,
            required_manager_user_id=admin.id if is_limited_manager(admin) else None,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Клиент не найден — пусть войдёт в кабинет") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Карта разбора нужна только машинокомплектам; авто под учёт её не заполняют.
    # В фоне: шлюз SMS не должен держать ответ менеджеру.
    client = cabinet_store.get_user_by_telegram_id(body.telegram_id)
    if deal.kind == "kit" and client and client.consent_service and (client.phone or "").strip():
        from app.services.sms_by import notify_deal_added_fill_map

        background_tasks.add_task(notify_deal_added_fill_map, phone=client.phone, car=deal.title)
    return deal


@router.patch("/admin/deals/{deal_id}", response_model=DealOut)
def admin_update_deal(
    deal_id: int,
    body: DealUpdate,
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
) -> DealOut:
    _require_managed_deal(deal_id, actor)
    if is_limited_manager(actor) and not body.model_fields_set <= _MANAGER_DEAL_FIELDS:
        raise HTTPException(status_code=403, detail="Эти данные сделки меняет администратор")
    try:
        deal = cabinet_store.update_deal(deal_id, body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not deal:
        raise HTTPException(status_code=404, detail="Deal not found")
    return deal


class SpecsBackfillOut(BaseModel):
    """Итог массового заполнения характеристик из каталога."""

    updated: list[int] = Field(default_factory=list)
    unchanged: list[int] = Field(default_factory=list)
    not_found: list[int] = Field(default_factory=list)
    checked: int = 0


@router.post("/admin/deals/specs-backfill", response_model=SpecsBackfillOut)
def admin_backfill_deal_specs(
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
    only_missing: bool = True,
) -> SpecsBackfillOut:
    """Подтянуть из каталога пустые характеристики (цвет, двигатель, …) у всех сделок.

    Заполненные поля не трогаются. ``only_missing`` — только сделки без цвета или двигателя.
    """
    from app.services.deal_specs_fill import needs_header_specs, specs_filled_from_catalog

    deals = (
        cabinet_store.list_deals_for_manager(actor.id)
        if is_limited_manager(actor)
        else cabinet_store.list_all_deals()
    )
    out = SpecsBackfillOut()
    for deal in deals:
        if only_missing and not needs_header_specs(deal):
            continue
        out.checked += 1
        result = specs_filled_from_catalog(deal)
        if result is None:
            out.not_found.append(deal.id)
            continue
        specs, changed = result
        if not changed:
            out.unchanged.append(deal.id)
            continue
        cabinet_store.update_deal(deal.id, DealUpdate(specs=specs))
        out.updated.append(deal.id)
    return out


@router.post("/admin/deals/{deal_id}/specs-from-lot", response_model=DealOut)
def admin_fill_deal_specs_from_lot(
    deal_id: int,
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
    overwrite: bool = False,
) -> DealOut:
    """Заполнить характеристики одной сделки из лота в каталоге (пустые поля, или все при overwrite)."""
    from app.services.deal_specs_fill import specs_filled_from_catalog

    _require_managed_deal(deal_id, actor)
    deal = cabinet_store.get_deal(deal_id)
    if not deal:
        raise HTTPException(status_code=404, detail="Deal not found")
    result = specs_filled_from_catalog(deal, overwrite=overwrite)
    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Лот не найден в каталоге — заполните цвет и двигатель вручную",
        )
    specs, changed = result
    if not changed:
        return deal
    updated = cabinet_store.update_deal(deal_id, DealUpdate(specs=specs))
    return updated or deal


@router.post("/admin/deals/{deal_id}/claims/{claim_id}", response_model=DealOut)
def admin_set_claim_status(
    deal_id: int,
    claim_id: int,
    body: DealClaimStatusUpdate,
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
) -> DealOut:
    _require_managed_deal(deal_id, actor)
    deal = cabinet_store.set_claim_status(deal_id, claim_id, body.status)
    if not deal:
        raise HTTPException(status_code=404, detail="Claim not found")
    return deal


@router.post("/admin/deals/{deal_id}/payment", response_model=DealOut)
def admin_update_payment(
    deal_id: int,
    body: PaymentStageUpdate,
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
) -> DealOut:
    # Менеджер закрывает оплату только по своим сделкам.
    _require_managed_deal(deal_id, actor)
    try:
        deal = cabinet_store.update_payment_stage(
            deal_id,
            stage=int(body.stage),
            paid=bool(body.paid),
            paid_on=body.paid_on,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not deal:
        raise HTTPException(status_code=404, detail="Deal not found")
    return deal


@router.post("/admin/deals/{deal_id}/stages/{stage_key}", response_model=DealOut)
def admin_update_stage(
    deal_id: int,
    stage_key: StageKey,
    body: StageUpdate,
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
) -> DealOut:
    _require_managed_deal(deal_id, actor)
    if stage_key not in STAGE_KEYS:
        raise HTTPException(status_code=422, detail="Invalid stage")
    deal = cabinet_store.update_stage(deal_id, stage_key, body)
    if not deal:
        raise HTTPException(status_code=404, detail="Deal not found")
    return deal


@router.delete("/admin/deals/{deal_id}/media/{media_id}", status_code=204)
def admin_delete_deal_photo(
    deal_id: int,
    media_id: int,
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
) -> Response:
    try:
        cabinet_store.delete_deal_photo(deal_id, media_id, actor=actor)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Автомобиль или фото не найдены") from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=409, detail="Не удалось удалить файл фотографии. Попробуйте снова.") from exc
    return Response(status_code=204)


@router.post("/admin/deals/{deal_id}/media", response_model=DealMediaOut)
async def admin_upload_media(
    deal_id: int,
    actor: Annotated[UserOut, Depends(require_admin_or_key)],
    file: UploadFile = File(...),
    kind: Literal["photo", "document"] = Form("photo"),
    stage_key: StageKey | None = Form(None),
    caption: str = Form(""),
) -> DealMediaOut:
    if cabinet_store.get_deal(deal_id) is None:
        raise HTTPException(status_code=404, detail="Deal not found")
    _require_managed_deal(deal_id, actor)
    content = await file.read()
    if not content:
        raise HTTPException(status_code=422, detail="Empty file")
    if len(content) > 25 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File too large (max 25MB)")
    try:
        return cabinet_store.add_media(
            deal_id=deal_id,
            kind=kind,  # type: ignore[arg-type]
            content=content,
            filename=file.filename or "file",
            stage_key=stage_key,
            caption=caption,
            content_type=file.content_type or "",
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Deal not found") from exc


_EXT_BY_TYPE = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}


async def _download_auction_photo(url: str) -> tuple[bytes, str]:
    """Fresh bytes for one auction photo: CDN through the lot-image proxy,
    our own `/api/lot-photos/...` archive from disk or from the Windows node."""
    from app.routers.lot_image import fetch_lot_image
    from app.services.lot_photos import resolve_photo_file
    from app.services.scraper_proxy import scraper_api_base

    raw = url.strip()
    if raw.startswith("/api/lot-photos/"):
        parts = raw.split("?")[0].split("/")
        if len(parts) >= 5:
            path = resolve_photo_file(parts[3], parts[4])
            if path is not None:
                return path.read_bytes(), mimetypes.guess_type(path.name)[0] or "image/jpeg"
        base = scraper_api_base()
        if not base:
            raise HTTPException(status_code=404, detail="Photo not found")
        import httpx

        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0)) as client:
            res = await client.get(f"{base}{raw}")
        if res.status_code >= 400 or len(res.content) < 600:
            raise HTTPException(status_code=502, detail=f"Photo upstream {res.status_code}")
        return res.content, (res.headers.get("content-type") or "image/jpeg").split(";")[0]
    if raw.startswith("/api/lot-image"):
        from urllib.parse import parse_qs, urlparse

        raw = (parse_qs(urlparse(raw).query).get("u") or [""])[0]
    data, ctype, _ = await fetch_lot_image(raw, wait_for_chrome=True)
    return data, ctype


@router.post("/admin/deals/{deal_id}/media/from-url", response_model=DealMediaOut)
async def admin_import_media_from_url(
    deal_id: int,
    body: DealMediaFromUrl,
    _: Annotated[UserOut, Depends(require_admin_or_key)],
) -> DealMediaOut:
    """Server downloads the auction photo and stores it with the deal (VPS disk),
    so the client never depends on the auction CDN or the manager's browser."""
    if cabinet_store.get_deal(deal_id) is None:
        raise HTTPException(status_code=404, detail="Deal not found")
    data, ctype = await _download_auction_photo(body.url)
    if len(data) > 25 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File too large (max 25MB)")
    ctype = (ctype or "image/jpeg").lower()
    if not ctype.startswith("image/"):
        ctype = "image/jpeg"
    try:
        return cabinet_store.add_media(
            deal_id=deal_id,
            kind="photo",
            content=data,
            filename=f"auction-{body.index}{_EXT_BY_TYPE.get(ctype, '.jpg')}",
            stage_key=body.stage_key,
            caption=body.caption,
            content_type=ctype,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Deal not found") from exc


@router.get("/media/{media_id}")
def get_media(
    media_id: int,
    settings: Annotated[Settings, Depends(get_settings)],
    user: Annotated[UserOut | None, Depends(get_optional_user)] = None,
    access_token: str | None = Query(None),
) -> FileResponse:
    viewer = user
    if viewer is None and access_token:
        from app.services.auth_deps import decode_access_token

        payload = decode_access_token(access_token, settings)
        telegram_id = int(payload["sub"])
        viewer = cabinet_store.get_user_by_telegram_id(telegram_id)
    if viewer is None:
        raise HTTPException(status_code=401, detail="Auth required")

    info = cabinet_store.get_media_file(media_id)
    if not info:
        raise HTTPException(status_code=404, detail="Media not found")
    path, filename, kind = info
    if not viewer.is_admin and not cabinet_store.media_belongs_to_user(media_id, viewer.id):
        deal_id = cabinet_store.media_deal_id(media_id)
        # Логист видит фото машин на доске логистики.
        logist_ok = viewer.is_logist and deal_id is not None
        manager_ok = (
            viewer.is_manager
            and deal_id is not None
            # Все менеджеры видят фото в общем списке клиентов, как и сами сделки.
            and (kind == "photo" or cabinet_store.manager_owns_deal(manager_id=viewer.id, deal_id=deal_id))
        )
        if not (logist_ok or manager_ok):
            raise HTTPException(status_code=403, detail="Forbidden")
    media_type = mimetypes.guess_type(filename)[0] or (
        "image/jpeg" if kind == "photo" else "application/octet-stream"
    )
    return FileResponse(
        path,
        media_type=media_type,
        filename=filename,
        content_disposition_type="inline" if kind == "photo" else "attachment",
    )

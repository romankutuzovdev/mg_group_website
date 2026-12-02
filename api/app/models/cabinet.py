from __future__ import annotations

from datetime import date

from typing import Literal

from pydantic import BaseModel, Field, field_validator

StageKey = Literal[
    "selection",
    "auction",
    "origin",
    "ocean",
    "belarus",
    "delivery",
]
OriginRegion = Literal["usa", "uk", "china", "korea"]
OriginPoint = Literal["dismantle", "port"]
DealKind = Literal["car", "kit"]  # авто | машинокомплект
# Разборка машинокомплекта США. Пусто: старая сделка на общем бланке США.
DismantleYard = Literal["", "new_jersey", "texas"]
StageStatus = Literal["pending", "active", "done"]
DealStatus = Literal["active", "completed", "cancelled"]
MediaKind = Literal["photo", "document"]
# Где сейчас машина. Менеджер ставит вручную, "" = ещё не выставлен.
CarStatus = Literal[
    "", "purchased", "at_yard", "in_transit", "at_port", "customs", "arrived", "delivered"
]
CAR_ARRIVED_STATUSES: tuple[str, ...] = ("arrived", "delivered")
ClaimStatus = Literal["open", "resolved"]

ORIGIN_REGION_LABELS: dict[OriginRegion, str] = {
    "usa": "США",
    "uk": "Англия",
    "china": "Китай",
    "korea": "Корея",
}


def origin_point_for_kind(kind: DealKind) -> OriginPoint:
    """Kits go through dismantle; whole cars ship from port."""
    return "dismantle" if kind == "kit" else "port"


def region_label(region: OriginRegion) -> str:
    return ORIGIN_REGION_LABELS.get(region, region)

STAGE_KEYS: tuple[StageKey, ...] = (
    "selection",
    "auction",
    "origin",
    "ocean",
    "belarus",
    "delivery",
)

# Машинокомплект: аукцион → разборка → дорога до Беларуси.
KIT_STAGE_KEYS: tuple[StageKey, ...] = (
    "auction",
    "origin",
    "belarus",
)

# Stages shown on the interactive route map (after auction).
MAP_STAGE_KEYS: tuple[StageKey, ...] = (
    "origin",
    "ocean",
    "belarus",
    "delivery",
)

STAGE_LABELS: dict[StageKey, str] = {
    "selection": "Подбор лота",
    "auction": "Аукцион",
    "origin": "Локация",
    "ocean": "Море",
    "belarus": "Беларусь",
    "delivery": "Клиент",
}

# Legacy keys remapped on read / migrate
LEGACY_STAGE_MAP: dict[str, StageKey] = {
    "logistics_usa": "origin",
    "ocean_customs": "ocean",
}


def origin_stage_label(origin_point: OriginPoint) -> str:
    return "Разборка" if origin_point == "dismantle" else "Порт"


def stage_keys_for_kind(kind: DealKind) -> tuple[StageKey, ...]:
    return KIT_STAGE_KEYS if kind == "kit" else STAGE_KEYS


def stage_label(key: StageKey, *, kind: DealKind, origin_point: OriginPoint) -> str:
    if kind == "kit":
        if key == "auction":
            return "Аукцион"
        if key == "origin":
            return "Разборка"
        if key == "belarus":
            return "Дорога до Беларуси"
    if key == "origin":
        return origin_stage_label(origin_point)
    return STAGE_LABELS[key]


class TelegramAuthPayload(BaseModel):
    id: int
    first_name: str = ""
    last_name: str = ""
    username: str = ""
    photo_url: str = ""
    auth_date: int
    hash: str


class TelegramWebAppAuthPayload(BaseModel):
    """Raw `Telegram.WebApp.initData` query string from Mini App."""

    init_data: str = Field(..., min_length=1)


class PasswordLoginPayload(BaseModel):
    login: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)
    consent_service: bool = False
    consent_privacy: bool = False


class RegisterSendCodePayload(BaseModel):
    phone: str = Field(..., min_length=7, max_length=40)


class RegisterConfirmPayload(BaseModel):
    phone: str = Field(..., min_length=7, max_length=40)
    code: str = Field(..., min_length=4, max_length=12)
    password: str = Field(..., min_length=4, max_length=64)
    first_name: str = Field("", max_length=80)
    last_name: str = Field("", max_length=80)
    consent_marketing: bool = False
    consent_service: bool = True
    consent_privacy: bool = False


class CreateClientAccountPayload(BaseModel):
    """Manager creates a cabinet login: phone = login, password set by manager."""

    phone: str = Field("", max_length=40)
    password: str = Field(..., min_length=4, max_length=64)
    first_name: str = Field("", max_length=80)
    last_name: str = Field("", max_length=80)
    send_sms: bool = True

    def normalized_phone(self) -> str:
        from app.services.passwords import normalize_phone

        raw = (self.phone or "").strip()
        if not raw:
            raise ValueError("Укажите телефон клиента")
        return normalize_phone(raw)


class ResetClientPasswordPayload(BaseModel):
    password: str = Field(..., min_length=4, max_length=64)
    send_sms: bool = True


class ClientNameUpdate(BaseModel):
    first_name: str = Field(..., min_length=1, max_length=80)
    last_name: str = Field("", max_length=80)

    @field_validator("first_name", "last_name")
    @classmethod
    def trim_name(cls, value: str, info) -> str:
        value = value.strip()
        if info.field_name == "first_name" and not value:
            raise ValueError("Укажите имя клиента")
        return value


class UserCredentialsUpdate(BaseModel):
    """Админ меняет логин (телефон) и/или пароль любому пользователю."""

    phone: str | None = Field(default=None, max_length=32)
    password: str | None = Field(default=None, min_length=4, max_length=64)


class UserOut(BaseModel):
    id: int
    telegram_id: int
    username: str = ""
    first_name: str = ""
    last_name: str = ""
    photo_url: str = ""
    phone: str = ""
    is_admin: bool = False
    is_manager: bool = False
    # Логист: видит и ведёт только логистику (контейнеры, SMS).
    is_logist: bool = False
    # Менеджер, за которым закреплён клиент (аккаунт с телефоном).
    manager_user_id: int = 0
    consent_marketing: bool = False
    consent_service: bool = False
    created_at: str


class ClientAccountCreatedOut(BaseModel):
    user: UserOut
    phone: str
    password: str
    login: str
    sms_sent: bool = False
    sms_skipped: bool = False
    sms_error: str = ""


class DealFillMapSmsOut(BaseModel):
    """Result of manager SMS: fill dismantle map + new cabinet password."""

    deal_id: int
    car: str = ""
    phone: str = ""
    login: str = ""
    password: str = ""
    sms_sent: bool = False
    sms_skipped: bool = False
    sms_error: str = ""
    message: str = ""


class UserRoleUpdate(BaseModel):
    """Owner admin gives or takes the manager / logist role. Omitted = unchanged."""

    is_manager: bool | None = None
    is_logist: bool | None = None


class ClientManagerUpdate(BaseModel):
    manager_user_id: int = Field(gt=0)
    expected_manager_user_id: int = Field(ge=0)


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class DealMediaOut(BaseModel):
    id: int
    deal_id: int
    stage_key: StageKey | None = None
    kind: MediaKind
    url: str
    filename: str = ""
    caption: str = ""
    created_at: str


class DealClaimOut(BaseModel):
    id: int
    deal_id: int
    text: str
    status: ClaimStatus = "open"
    created_at: str
    photos: list[DealMediaOut] = Field(default_factory=list)


class DealClaimStatusUpdate(BaseModel):
    status: ClaimStatus


class DealMediaFromUrl(BaseModel):
    """Auction photo the server downloads itself and keeps with the deal."""

    url: str = Field(..., min_length=8, max_length=2000)
    stage_key: StageKey | None = "auction"
    caption: str = "С аукциона"
    index: int = Field(1, ge=1, le=200)


class DealStageOut(BaseModel):
    key: StageKey
    label: str
    status: StageStatus
    note: str = ""
    updated_at: str | None = None


class DealSpecs(BaseModel):
    """Structured lot/vehicle fields from Bid.cars / Copart / IAAI (not free-text notes)."""

    location: str = ""
    odometer: str = ""
    category: str = ""
    body_style: str = ""
    engine: str = ""
    cylinders: str = ""
    fuel: str = ""
    transmission: str = ""
    drive: str = ""
    exterior_color: str = ""
    primary_damage: str = ""
    secondary_damage: str = ""
    loss_type: str = ""
    start_code: str = ""
    key_info: str = ""
    sale_document: str = ""
    seller: str = ""


class DealOut(BaseModel):
    id: int
    title: str
    vin: str = ""
    lot_number: str = ""
    lot_url: str = ""
    tracking_url: str = ""
    # Dropbox (or other) gallery of dismantle / разбор photos — kits.
    dismantle_photos_url: str = ""
    status: DealStatus
    purchase_date: date | None = None
    car_status: CarStatus = ""
    note: str = ""
    price: float = 0
    currency: Literal["USD", "GBP"] = "USD"
    kind: DealKind = "kit"
    origin_region: OriginRegion = "usa"
    origin_point: OriginPoint = "dismantle"
    dismantle_yard: DismantleYard = ""
    specs: DealSpecs = Field(default_factory=DealSpecs)
    client_telegram_id: int = 0
    client_name: str = ""
    client_username: str = ""
    client_manager_user_id: int = 0
    manager_user_id: int = 0
    manager_telegram_id: int = 0
    manager_name: str = ""
    manager_username: str = ""
    payment_stage1_paid: bool = False
    payment_stage1_at: str | None = None
    payment_stage1_due: str | None = None
    payment_stage2_paid: bool = False
    payment_stage2_at: str | None = None
    payment_stage2_due: str | None = None
    created_at: str
    updated_at: str
    stages: list[DealStageOut] = Field(default_factory=list)
    media: list[DealMediaOut] = Field(default_factory=list)
    claims: list[DealClaimOut] = Field(default_factory=list)


class DealCreate(BaseModel):
    telegram_id: int
    title: str
    vin: str = ""
    lot_number: str = ""
    lot_url: str = ""
    tracking_url: str = ""
    dismantle_photos_url: str = ""
    note: str = ""
    price: float = 0
    currency: Literal["USD", "GBP"] = "USD"
    status: DealStatus = "active"
    purchase_date: date | None = None
    kind: DealKind = "kit"
    origin_region: OriginRegion = "usa"
    # Ignored if kind is set — derived from kind on create.
    origin_point: OriginPoint | None = None
    dismantle_yard: DismantleYard = ""
    specs: DealSpecs | None = None
    manager_user_id: int | None = None
    payment_stage1_due: str = ""
    payment_stage2_due: str = ""


class DealUpdate(BaseModel):
    purchase_date: date | None = None
    title: str | None = None
    vin: str | None = None
    lot_number: str | None = None
    lot_url: str | None = None
    tracking_url: str | None = None
    dismantle_photos_url: str | None = None
    note: str | None = None
    price: float | None = None
    currency: Literal["USD", "GBP"] | None = None
    status: DealStatus | None = None
    car_status: CarStatus | None = None
    kind: DealKind | None = None
    origin_region: OriginRegion | None = None
    origin_point: OriginPoint | None = None
    dismantle_yard: DismantleYard | None = None
    specs: DealSpecs | None = None
    manager_user_id: int | None = None
    payment_stage1_due: str | None = None
    payment_stage2_due: str | None = None


class StageUpdate(BaseModel):
    status: StageStatus
    note: str = ""


class PaymentStageUpdate(BaseModel):
    """Manager marks payment stage 1 or 2 as closed (paid)."""

    stage: Literal[1, 2]
    paid: bool = True
    # Дата фактической оплаты из календаря; пусто — сейчас.
    paid_on: date | None = None


class FavoriteCreate(BaseModel):
    lot_id: str = Field(..., min_length=1)


class FavoriteLotOut(BaseModel):
    lot_id: str
    slug: str
    title: str
    year: int = 0
    make: str = ""
    model: str = ""
    image_url: str = ""
    current_bid: float = 0
    currency: str = "USD"
    auction_date: str = ""
    region: str = ""
    source: str = ""
    created_at: str = ""


class DismantleCellOut(BaseModel):
    key: str
    num: int | None = None
    section: str = ""
    name: str
    name_en: str = ""
    qty: str = ""
    packing: str = ""
    note: str = ""
    is_note_only: bool = False


class DismantleMapColumns(BaseModel):
    qty: str = "Кол"
    qty_hint: str | None = None
    packing: str | None = "Доп упак"
    note: str = "Примечание"
    name_en: bool = False


class DismantleMapOut(BaseModel):
    deal_id: int
    title: str = "Карта разбора"
    variant: str = "uk"
    origin_region: str = "usa"
    dismantle_yard: str = ""
    lot_number: str = ""
    vin: str = ""
    deal_title: str = ""
    vehicle_label: str = ""
    vehicle_header_hint: str = ""
    general_note: str = ""
    # Шапка бланка разборки (New Jersey): строки «авто · цвет · VIN» и «Engine · Stock#».
    header_lines: list[str] = Field(default_factory=list)
    # Код машины на разборке (New Jersey, «X000» в бланке). Ставит менеджер.
    yard_code: str = ""
    sections: list[str] = Field(default_factory=list)
    cells: list[DismantleCellOut] = Field(default_factory=list)
    columns: DismantleMapColumns = Field(default_factory=DismantleMapColumns)
    qty_choices: list[str] = Field(default_factory=list)
    updated_at: str | None = None
    completed: bool = False
    completed_at: str | None = None
    has_saved_content: bool = False


class DismantleCellPatch(BaseModel):
    qty: str | None = None
    packing: str | None = None
    note: str | None = None


class DismantleMapSourceOut(BaseModel):
    deal_id: int
    deal_title: str
    vin: str = ""
    lot_number: str = ""
    filled_cells: int = 0
    completed: bool = False
    updated_at: str | None = None


class DismantleMapCopyIn(BaseModel):
    source_deal_id: int = Field(gt=0)


class DismantleMetaPatch(BaseModel):
    vehicle_label: str | None = None
    general_note: str | None = None
    completed: bool | None = None
    # Только менеджер (проверяется в роутере).
    yard_code: str | None = None


def deal_has_arrived(deal: DealOut) -> bool:
    """Машина у клиента: только тогда он может оставить заметку о недостаче."""
    if deal.status == "completed" or deal.car_status in CAR_ARRIVED_STATUSES:
        return True
    last_key = stage_keys_for_kind(deal.kind)[-1]
    return any(s.key == last_key and s.status == "done" for s in deal.stages)

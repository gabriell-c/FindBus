from datetime import datetime, date
from pydantic import BaseModel, Field, computed_field, ConfigDict

from src.utc import agora_utc, utc_from_ts


class City(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)
    id: int | None = None
    ibge_id: str | None = None
    name: str
    state: str
    lat: float = Field(..., alias="latitude")
    lon: float = Field(..., alias="longitude")
    population: int | None = None
    slug_clickbus: str | None = None
    slug_buser: str | None = None
    slug_flixbus: str | None = None
    slug_queropassagem: str | None = None
    slug_deonibus: str | None = None
    slug_buson: str | None = None
    slug_blablacar: str | None = None
    aliases: list[str] = Field(default_factory=list)


class TripSegment(BaseModel):
    origin_city: City
    destination_city: City
    departure: datetime
    arrival: datetime
    price_brl: float
    bus_company: str
    source: str
    bus_type: str | None = None
    booking_url: str | None = None
    stops: list[str] = Field(default_factory=list)
    # T3 (aditivo — default vazio, contrato atual intacto): dados já pagos
    # pelas BFFs que antes eram descartados. A API/webapp expõem depois.
    amenities: list[str] = Field(default_factory=list)
    terminal: str | None = None  # rodoviaria/terminal de partida
    original_price_brl: float | None = None  # preço antes do desconto
    seats_available: int | None = None  # DeOnibus: butacas (lugares livres)

    @computed_field
    @property
    def duration_minutes(self) -> float:
        return (self.arrival - self.departure).total_seconds() / 60


class ConnectionInfo(BaseModel):
    hub_city: City
    arrival_first_leg: datetime
    departure_second_leg: datetime
    requires_terminal_change: bool = False

    @computed_field
    @property
    def waiting_minutes(self) -> float:
        return (self.departure_second_leg - self.arrival_first_leg).total_seconds() / 60


class RouteOption(BaseModel):
    legs: list[TripSegment]
    connection: ConnectionInfo | None = None
    direct_reference_price: float | None = None

    @computed_field
    @property
    def total_price(self) -> float:
        return sum(leg.price_brl for leg in self.legs)

    @computed_field
    @property
    def total_duration_minutes(self) -> float:
        first_departure = self.legs[0].departure
        last_arrival = self.legs[-1].arrival
        return (last_arrival - first_departure).total_seconds() / 60

    @computed_field
    @property
    def is_direct(self) -> bool:
        return len(self.legs) == 1

    @computed_field
    @property
    def savings_brl(self) -> float:
        if self.direct_reference_price is None or self.direct_reference_price <= 0:
            return 0.0
        # clamp: baldeação mais cara que a direta NUNCA exibe "economia" negativa.
        return round(max(self.direct_reference_price - self.total_price, 0.0), 2)

    @computed_field
    @property
    def savings_pct(self) -> float:
        if self.direct_reference_price is None or self.direct_reference_price <= 0:
            return 0.0
        return round((self.savings_brl / self.direct_reference_price) * 100, 2)


class SearchResult(BaseModel):
    origin: City
    destination: City
    travel_date: date
    direct_routes: list[RouteOption] = Field(default_factory=list)
    combined_routes: list[RouteOption] = Field(default_factory=list)
    # MODEL-1: selo AWARE UTC do relógio central (src/utc), nunca local/naive
    # (campo informativo — a data de viagem segue sendo DATA local via utc).
    searched_at: datetime = Field(default_factory=lambda: utc_from_ts(agora_utc()))

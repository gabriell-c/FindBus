from datetime import datetime, date
from typing import Optional, List
from pydantic import BaseModel, Field, computed_field, ConfigDict


class City(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)
    id: Optional[int] = None
    ibge_id: Optional[str] = None
    name: str
    state: str
    lat: float = Field(..., alias="latitude")
    lon: float = Field(..., alias="longitude")
    population: Optional[int] = None
    slug_clickbus: Optional[str] = None
    slug_buser: Optional[str] = None
    slug_flixbus: Optional[str] = None
    slug_queropassagem: Optional[str] = None
    slug_deonibus: Optional[str] = None
    slug_buson: Optional[str] = None
    slug_blablacar: Optional[str] = None
    aliases: List[str] = Field(default_factory=list)


class TripSegment(BaseModel):
    origin_city: City
    destination_city: City
    departure: datetime
    arrival: datetime
    price_brl: float
    bus_company: str
    source: str
    bus_type: Optional[str] = None
    booking_url: Optional[str] = None
    stops: List[str] = Field(default_factory=list)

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
    legs: List[TripSegment]
    connection: Optional[ConnectionInfo] = None
    direct_reference_price: Optional[float] = None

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
        return round(self.direct_reference_price - self.total_price, 2)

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
    direct_routes: List[RouteOption] = Field(default_factory=list)
    combined_routes: List[RouteOption] = Field(default_factory=list)
    searched_at: datetime = Field(default_factory=datetime.now)

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class PlaceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    address: str | None = None
    normalized_address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    description: str | None = None
    category: str | None = None
    source: str | None = None
    phone_number: str | None = None
    website_url: str | None = None
    platform_video_id: str | None = None
    video_url: str | None = None
    created_at: datetime
    updated_at: datetime


class PlaceMini(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str | UUID
    name: str
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    category: str | None = None
    video_count: int = 1
    matched_video_count: int | None = None
    is_saved: bool = False


class VideoMini(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str | UUID
    platform: str
    platform_video_id: str
    video_url: str
    title: str | None = None
    caption: str | None = None
    duration_seconds: float | None = None
    thumbnail_url: str | None = None
    mp4_url: str | None = None
    author_name: str | None = None
    created_at: datetime
    is_saved: bool = False


class MatchInfo(BaseModel):
    confidence_status: str
    evidence_sources: list | dict | None = None


class NearbyVideoItem(BaseModel):
    video: VideoMini
    place: PlaceMini
    match: MatchInfo
    distance_m: float | None = None


class PlaceVideoMatchItem(BaseModel):
    video: VideoMini
    confidence_status: str
    evidence_sources: list | dict | None = None
    matched_at: datetime


class HotPlaceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    category: str | None = None
    description: str | None = None
    video_count: int = 0
    video_place_count: int = 1
    save_count: int = 0
    hot_score: int = 0
    platform_video_id: str | None = None
    video_url: str | None = None
    author_name: str | None = None
    video_caption: str | None = None
    thumbnail_url: str | None = None
    mp4_url: str | None = None


class GeocodeCandidate(BaseModel):
    label: str
    short_name: str
    latitude: float
    longitude: float
    score: float | None = None


class ReverseGeocodeResponse(BaseModel):
    label: str
    street: str | None = None
    district: str | None = None
    city: str | None = None


class VisualSearchPlaceItem(BaseModel):
    place_id: str | None = None
    group_id: str
    name: str
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    category: str | None = "Quán ăn"
    video_url: str | None = None
    platform_video_id: str | None = None
    thumbnail_url: str | None = None
    mp4_url: str | None = None
    video_count: int = 1
    probability: float | None = None
    rank: int | None = None


class VisualSearchResponse(BaseModel):
    decision: str
    probability: float | None = None
    threshold: float | None = None
    latency_ms: int | None = None
    matched_place: VisualSearchPlaceItem | None = None
    similar_places: list[VisualSearchPlaceItem] = []
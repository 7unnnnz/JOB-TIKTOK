from typing import Optional, List
from datetime import datetime
from pydantic import BaseModel, Field

class NicheBase(BaseModel):
    name: str
    keywords_json: str = "[]"
    hashtag_sets_json: str = "[]"
    caption_templates_json: str = "[]"
    bio_templates_json: str = "[]"
    avatar_folder_path: Optional[str] = None
    video_folder_path: Optional[str] = None

class NicheCreate(NicheBase):
    pass

class NicheUpdate(BaseModel):
    name: Optional[str] = None
    keywords_json: Optional[str] = None
    hashtag_sets_json: Optional[str] = None
    caption_templates_json: Optional[str] = None
    bio_templates_json: Optional[str] = None
    avatar_folder_path: Optional[str] = None
    video_folder_path: Optional[str] = None

class NicheResponse(NicheBase):
    id: int
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}

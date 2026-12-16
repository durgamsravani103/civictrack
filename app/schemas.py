import re
from typing import Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator


CATEGORIES = ("Roads", "Lighting", "Waste", "Water", "Parks", "Other")
PRIORITIES = ("Low", "Normal", "High", "Urgent")
STATUSES = ("Reported", "In Progress", "Resolved")


class UserCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=72)

    @field_validator("name")
    @classmethod
    def name_must_contain_letters(cls, value: str) -> str:
        if not any(character.isalpha() for character in value):
            raise ValueError("Name must contain at least one letter.")
        return value


class IssueCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=5, max_length=120)
    description: str = Field(min_length=10, max_length=3000)
    category: str
    priority: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    address: Optional[str] = Field(default=None, max_length=255)

    @field_validator("category")
    @classmethod
    def valid_category(cls, value: str) -> str:
        if value not in CATEGORIES:
            raise ValueError("Choose a valid issue category.")
        return value

    @field_validator("priority")
    @classmethod
    def valid_priority(cls, value: str) -> str:
        if value not in PRIORITIES:
            raise ValueError("Choose a valid priority.")
        return value

    @model_validator(mode="after")
    def valid_coordinates(self):
        if self.latitude is None and self.longitude is None:
            raise ValueError("Choose a location on the map.")
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Choose a location on the map.")
        if self.latitude is not None and not -90 <= self.latitude <= 90:
            raise ValueError("Latitude must be between -90 and 90.")
        if self.longitude is not None and not -180 <= self.longitude <= 180:
            raise ValueError("Longitude must be between -180 and 180.")
        return self

    @field_validator("address")
    @classmethod
    def clean_address(cls, value: Optional[str]) -> Optional[str]:
        if value is not None:
            value = re.sub(r"\s+", " ", value).strip()
        return value or None

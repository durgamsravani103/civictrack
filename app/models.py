from datetime import datetime

from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from .database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False)
    email = Column(String(255), unique=True, index=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20), nullable=False, default="citizen")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    issues = relationship("Issue", back_populates="user", cascade="all, delete-orphan")


class Issue(Base):
    __tablename__ = "issues"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(120), nullable=False)
    description = Column(Text, nullable=False)
    description_en = Column(Text, nullable=False, default="", server_default="")
    category = Column(String(40), nullable=False)
    priority = Column(String(20), nullable=False, default="Normal")
    ai_reason = Column(Text, nullable=False, default="", server_default="")
    status = Column(String(20), nullable=False, default="Reported")
    upvotes = Column(Integer, nullable=False, default=0, server_default="0")
    photo_path = Column(String(255), nullable=True)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    address = Column(String(255), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    user = relationship("User", back_populates="issues")

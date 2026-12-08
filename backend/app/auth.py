import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from fastapi import APIRouter, Depends, HTTPException, Header
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session
from sqlalchemy import func
from .database import get_db
from . import models as m, schemas as s

router = APIRouter(prefix="/api/auth", tags=["Authentication"])

def _secret():
    value = os.getenv("AUTH_SECRET_KEY", "")
    if len(value) < 32:
        raise HTTPException(503, "Authentication is not configured. Set AUTH_SECRET_KEY on the backend.")
    return value.encode()

def _hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 310000)
    return f"{salt}\u0024{digest.hex()}"

def _verify_password(password: str, stored: str) -> bool:
    try:
        salt, expected = stored.split("\u0024", 1)
        actual = _hash_password(password, salt).split("\u0024", 1)[1]
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False

def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

def _issue_token(user: m.UserAccount) -> str:
    payload = _b64(json.dumps({"sub": user.id, "email": user.email, "role": user.role, "exp": int(time.time()) + 86400 * 7}, separators=(",", ":")).encode())
    signature = _b64(hmac.new(_secret(), payload.encode(), hashlib.sha256).digest())
    return payload + "." + signature

def _user_out(user: m.UserAccount):
    return {"id": user.id, "email": user.email, "full_name": user.full_name, "role": user.role, "donor_id": user.donor_id, "center_id": user.center_id}

def validate_access_token(token: str, db: Session):
    try:
        payload, signature = token.split(".", 1)
        expected = _b64(hmac.new(_secret(), payload.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(signature, expected):
            raise ValueError("signature")
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if int(data["exp"]) < int(time.time()):
            raise ValueError("expired")
        user = db.get(m.UserAccount, int(data["sub"]))
        if not user or not user.active or user.email != data["email"] or user.role != data["role"]:
            raise ValueError("user")
        return user
    except Exception:
        return None

def get_current_user(authorization: str | None = Header(default=None), db: Session = Depends(get_db)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Please log in")
    user = validate_access_token(authorization[7:], db)
    if not user:
        raise HTTPException(401, "Session expired or invalid. Please log in again.")
    return user

class RegisterInput(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    role: str
    phone: str | None = None
    blood_group: str | None = None
    city: str | None = None
    age: int | None = Field(default=None, ge=18, le=65)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

class DonorLocationInput(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)

class LoginInput(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)

def bootstrap_admin(db: Session):
    email = os.getenv("ADMIN_EMAIL", "admin@gmail.com").strip().lower()
    password = os.getenv("ADMIN_INITIAL_PASSWORD", "")
    if not password:
        return
    if len(password) < 12:
        raise RuntimeError("ADMIN_INITIAL_PASSWORD must be at least 12 characters.")
    existing = db.query(m.UserAccount).filter(func.lower(m.UserAccount.email) == email).first()
    if not existing:
        db.add(m.UserAccount(email=email, full_name="LifeFlow Administrator", role="admin", password_hash=_hash_password(password)))
        db.commit()

@router.post("/register", status_code=201)
def register(data: RegisterInput, db: Session = Depends(get_db)):
    email = str(data.email).lower().strip()
    if data.role not in {"donor", "patient"}:
        raise HTTPException(403, "Only Donor and Patient accounts can register here.")
    if email == os.getenv("ADMIN_EMAIL", "admin@gmail.com").lower():
        raise HTTPException(403, "This email is reserved for the administrator.")
    if db.query(m.UserAccount).filter(func.lower(m.UserAccount.email) == email).first():
        raise HTTPException(409, "An account with this email already exists.")
    donor_id = None
    if data.role == "donor":
        if not all([data.phone, data.blood_group, data.city, data.age]):
            raise HTTPException(422, "Donor registration requires phone, blood group, city and age.")
        group = (data.blood_group or "").upper().replace("−", "-")
        if group not in s.BLOOD_GROUPS:
            raise HTTPException(422, "Invalid blood group.")
        donor = db.query(m.Donor).filter(func.lower(m.Donor.email) == email).first()
        if donor:
            if donor.full_name.lower() != data.full_name.lower():
                raise HTTPException(409, "This email belongs to an existing donor with a different name.")
            donor_id = donor.id
        else:
            donor = m.Donor(full_name=data.full_name, email=email, phone=data.phone or "", blood_group=group, city=data.city or "", age=data.age or 18, latitude=data.latitude, longitude=data.longitude)
            db.add(donor)
            db.flush()
            donor_id = donor.id
        if donor and data.latitude is not None and data.longitude is not None:
            donor.latitude = data.latitude
            donor.longitude = data.longitude
    user = m.UserAccount(email=email, full_name=data.full_name, role=data.role, password_hash=_hash_password(data.password), donor_id=donor_id)
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"access_token": _issue_token(user), "token_type": "bearer", "user": _user_out(user)}

@router.post("/login")
def login(data: LoginInput, db: Session = Depends(get_db)):
    email = str(data.email).lower().strip()
    admin_email = os.getenv("ADMIN_EMAIL", "admin@gmail.com").lower().strip()
    user = db.query(m.UserAccount).filter(func.lower(m.UserAccount.email) == email).first()
    if not user or not user.active or not _verify_password(data.password, user.password_hash):
        raise HTTPException(401, "Incorrect email or password.")
    if user.role == "admin" and email != admin_email:
        raise HTTPException(403, "This administrator account is not permitted.")
    return {"access_token": _issue_token(user), "token_type": "bearer", "user": _user_out(user)}

@router.get("/me")
def me(user: m.UserAccount = Depends(get_current_user)):
    return _user_out(user)

@router.patch("/location")
def update_my_donor_location(data: DonorLocationInput, user: m.UserAccount = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role != "donor" or not user.donor_id:
        raise HTTPException(403, "Only donor accounts can update donor GPS.")
    donor = db.get(m.Donor, user.donor_id)
    if not donor:
        raise HTTPException(404, "Donor profile not found.")
    donor.latitude = data.latitude
    donor.longitude = data.longitude
    db.commit()
    return {"message": "Your exact GPS location has been saved."}

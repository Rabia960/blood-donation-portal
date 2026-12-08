from contextlib import asynccontextmanager
from datetime import datetime
from math import radians, sin, cos, asin, sqrt
import os
from fastapi import FastAPI, Depends, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import func, inspect
from .database import Base, engine, get_db, SessionLocal
from . import models as m, schemas as s
from .auth import router as auth_router, bootstrap_admin, validate_access_token, get_current_user
from .push import router as push_router, send_push_for_notification
from fastapi.responses import JSONResponse

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    auth_db = next(get_db())
    try:
        bootstrap_admin(auth_db)
    finally:
        auth_db.close()

    # Additive columns for push-recipient account linking; existing data is preserved.
    with engine.begin() as connection:
        request_columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(blood_requests)").fetchall()} if engine.dialect.name == "sqlite" else {row["name"] for row in inspect(engine).get_columns("blood_requests")}
        account_columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(user_accounts)").fetchall()} if engine.dialect.name == "sqlite" else {row["name"] for row in inspect(engine).get_columns("user_accounts")}
        if "user_account_id" not in request_columns:
            connection.exec_driver_sql("ALTER TABLE blood_requests ADD COLUMN user_account_id INTEGER REFERENCES user_accounts(id)")
        if "center_id" not in account_columns:
            connection.exec_driver_sql("ALTER TABLE user_accounts ADD COLUMN center_id INTEGER REFERENCES centers(id)")

    columns = {
        column["name"]
        for column in inspect(engine).get_columns("centers")
    }

    if "location_precision" not in columns:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "ALTER TABLE centers ADD COLUMN "
                "location_precision VARCHAR(16) NOT NULL DEFAULT 'unknown'"
            )
            connection.exec_driver_sql(
                "UPDATE centers SET location_precision='exact' "
                "WHERE id IN (4, 7, 10, 15, 16, 18, 21, 23) "
                "AND latitude IS NOT NULL AND longitude IS NOT NULL"
            )
            connection.exec_driver_sql(
                "UPDATE centers SET location_precision='campus' "
                "WHERE id=14 AND latitude IS NOT NULL AND longitude IS NOT NULL"
            )

    # One-time correction: these two centres were mistakenly marked exact
    # using the administrator's remote browser location instead of on-site GPS.
    # Mark them unlocated so the admin can re-map their registered addresses.
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "UPDATE centers SET latitude=NULL, longitude=NULL, "
            "location_verified=FALSE, location_precision='unknown', "
            "location_source='Previous remote admin GPS cleared; address remapping required' "
            "WHERE id IN (11, 20) "
            "AND location_precision='exact' AND location_verified=TRUE"
        )

    yield

app = FastAPI(title="LifeFlow Blood Network API", version="1.0.0", description="Backend API for donor registration, blood inventory, emergency requests, appointments and donation history.", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(push_router)

@app.middleware("http")
async def protect_api_routes(request, call_next):
    path = request.url.path
    if path.startswith("/api/") and not path.startswith("/api/auth/"):
        authorization = request.headers.get("authorization", "")
        if not authorization.startswith("Bearer "):
            return JSONResponse(status_code=401, content={"detail": "Please log in to access this resource."})
        with SessionLocal() as auth_db:
            user = validate_access_token(authorization[7:], auth_db)
            if not user:
                return JSONResponse(status_code=401, content={"detail": "Your session is invalid or expired. Please log in again."})
    return await call_next(request)

origins = [
    "https://blood-donation-portal-eight.vercel.app",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]

extra_origins = os.getenv("FRONTEND_ORIGINS", "")
origins.extend(
    origin.strip()
    for origin in extra_origins.split(",")
    if origin.strip()
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(set(origins)),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
def create_notification(
    db: Session,
    recipient_type: str,
    recipient_id: int,
    title: str,
    message: str,
    notification_type: str,
):
    notification = m.Notification(
        recipient_type=recipient_type,
        recipient_id=recipient_id,
        title=title,
        message=message,
        notification_type=notification_type,
    )
    db.add(notification)
    try:
        db.flush()
        send_push_for_notification(db, notification)
    except Exception as exc:
        # Push delivery is best-effort; it must never block in-app notifications.
        print(f"FCM push skipped: {exc}")


def notify_admins(db: Session, title: str, message: str, notification_type: str):
    create_notification(
        db, "admin", 1, title, message, notification_type
    )


def notify_center_city(
    db: Session, city: str, title: str, message: str, notification_type: str
):
    centers = db.query(m.Center).filter(
        m.Center.active == True,
        func.lower(m.Center.city) == city.lower(),
    ).all()

    for center in centers:
        create_notification(
            db, "center", center.id, title, message, notification_type
        )

@app.get("/")
def root(): return {"name":"LifeFlow API", "status":"running", "docs":"/docs"}
@app.get("/health")
def health(): return {"status":"ok"}

@app.post("/api/donors", response_model=s.DonorOut, status_code=201)
def create_donor(data:s.DonorCreate, db:Session=Depends(get_db)):
    if db.query(m.Donor).filter(func.lower(m.Donor.email)==data.email.lower()).first(): raise HTTPException(409,"A donor with this email already exists")
    donor=m.Donor(**data.model_dump()); db.add(donor); db.flush()
    message = f"{donor.full_name} registered as an {donor.blood_group} donor in {donor.city}."
    notify_admins(db, "New donor registered", message, "donor_registered")
    notify_center_city(db, donor.city, "New donor in your city", message, "donor_registered")
    db.commit(); db.refresh(donor); return donor
@app.get("/api/donors", response_model=list[s.DonorOut])
def list_donors(blood_group:str|None=None, city:str|None=None, available:bool|None=None, limit:int=Query(100,ge=1,le=500), offset:int=Query(0,ge=0), db:Session=Depends(get_db)):
    q=db.query(m.Donor)
    if blood_group: q=q.filter(m.Donor.blood_group==blood_group.upper().replace("−","-"))
    if city: q=q.filter(func.lower(m.Donor.city)==city.lower())
    if available is not None: q=q.filter(m.Donor.available==available)
    return q.order_by(m.Donor.created_at.desc()).offset(offset).limit(limit).all()

@app.get("/api/donors/nearby")
def nearby_donors(
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    radius_km: float = Query(10, gt=0, le=500),
    blood_group: str | None = None,
    db: Session = Depends(get_db),
):
    donors = db.query(m.Donor).filter(
        m.Donor.available == True,
        m.Donor.latitude.isnot(None),
        m.Donor.longitude.isnot(None),
    )

    if blood_group:
        group = blood_group.upper().replace("−", "-")
        if group not in s.BLOOD_GROUPS:
            raise HTTPException(422, "Invalid blood group")
        donors = donors.filter(m.Donor.blood_group == group)

    results = []
    for donor in donors.all():
        lat1, lon1 = radians(latitude), radians(longitude)
        lat2, lon2 = radians(donor.latitude), radians(donor.longitude)
        dlat, dlon = lat2 - lat1, lon2 - lon1
        value = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
        distance = 6371 * 2 * asin(sqrt(value))

        if distance <= radius_km:
            results.append({
                "id": donor.id,
                "full_name": donor.full_name,
                "blood_group": donor.blood_group,
                "city": donor.city,
                "distance_km": round(distance, 2),
            })

    return sorted(results, key=lambda item: item["distance_km"])

@app.get("/api/donors/{donor_id}",response_model=s.DonorOut)
def get_donor(donor_id:int,db:Session=Depends(get_db)):
    obj=db.get(m.Donor,donor_id)
    if not obj: raise HTTPException(404,"Donor not found")
    return obj
@app.patch("/api/donors/{donor_id}/availability",response_model=s.DonorOut)
def donor_availability(donor_id:int,available:bool,db:Session=Depends(get_db)):
    obj=db.get(m.Donor,donor_id)
    if not obj: raise HTTPException(404,"Donor not found")
    obj.available=available; db.commit(); db.refresh(obj); return obj

@app.post("/api/centers",response_model=s.CenterOut,status_code=201)
def create_center(data:s.CenterCreate,db:Session=Depends(get_db)):
    if db.query(m.Center).filter(func.lower(m.Center.name)==data.name.lower()).first(): raise HTTPException(409,"Center already exists")
    obj=m.Center(**data.model_dump()); db.add(obj); db.flush()
    notify_admins(db, "New blood center registered", f"{obj.name} registered in {obj.city}.", "center_registered")
    db.commit(); db.refresh(obj); return obj
@app.get("/api/centers",response_model=list[s.CenterOut])
def list_centers(city:str|None=None,active:bool=True,db:Session=Depends(get_db)):
    q=db.query(m.Center).filter(m.Center.active==active)
    if city: q=q.filter(func.lower(m.Center.city)==city.lower())
    return q.order_by(m.Center.name).all()
@app.get("/api/centers/{center_id}",response_model=s.CenterOut)
def get_center(center_id:int,db:Session=Depends(get_db)):
    obj=db.get(m.Center,center_id)
    if not obj: raise HTTPException(404,"Center not found")
    return obj

@app.patch("/api/centers/{center_id}/location", response_model=s.CenterOut)
def update_center_location(center_id: int, data: s.CenterLocationUpdate, user: m.UserAccount = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role != "admin":
        raise HTTPException(403, "Only an administrator can verify a blood-centre GPS location.")
    center = db.get(m.Center, center_id)
    if not center:
        raise HTTPException(404, "Blood centre not found.")
    center.latitude = data.latitude
    center.longitude = data.longitude
    center.location_verified = True
    center.location_precision = "exact"
    center.location_source = "GPS captured on-site by administrator"
    db.commit()
    db.refresh(center)
    return center

@app.patch("/api/centers/{center_id}/address-location", response_model=s.CenterOut)
def update_center_address_location(center_id: int, data: s.CenterAddressLocationUpdate, user: m.UserAccount = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.role != "admin":
        raise HTTPException(403, "Only an administrator can map centre addresses.")
    center = db.get(m.Center, center_id)
    if not center:
        raise HTTPException(404, "Blood centre not found.")
    if center.location_precision == "exact" and center.location_verified:
        raise HTTPException(409, "This centre already has on-site verified GPS.")
    center.latitude = data.latitude
    center.longitude = data.longitude
    center.location_verified = False
    center.location_precision = "address"
    center.location_source = "Address geocoded; on-site GPS verification pending"
    db.commit()
    db.refresh(center)
    return center

@app.get("/api/inventory")
def inventory(blood_group:str|None=None,city:str|None=None,db:Session=Depends(get_db)):
    q=db.query(m.Inventory,m.Center).join(m.Center).filter(m.Center.active==True)
    if blood_group: q=q.filter(m.Inventory.blood_group==blood_group.upper().replace("−","-"))
    if city: q=q.filter(func.lower(m.Center.city)==city.lower())
    rows=q.order_by(m.Center.name,m.Inventory.blood_group).all()
    return [{"id":i.id,"center_id":c.id,"center_name":c.name,"city":c.city,"blood_group":i.blood_group,"units":i.units,"status":"Critical" if i.units<=2 else "Low stock" if i.units<=4 else "Available","updated_at":i.updated_at} for i,c in rows]
@app.put("/api/centers/{center_id}/inventory/{blood_group}")
def set_inventory(center_id:int,blood_group:str,data:s.InventoryUpdate,db:Session=Depends(get_db)):
    group=blood_group.upper().replace("−","-")
    if group not in s.BLOOD_GROUPS: raise HTTPException(422,"Invalid blood group")
    if not db.get(m.Center,center_id): raise HTTPException(404,"Center not found")
    obj=db.query(m.Inventory).filter_by(center_id=center_id,blood_group=group).first()
    if not obj: obj=m.Inventory(center_id=center_id,blood_group=group,units=data.units); db.add(obj)
    else: obj.units=data.units
    center = db.get(m.Center, center_id)
    notify_admins(db, "Inventory updated", f"{group} stock at {center.name} is now {obj.units} unit(s).", "inventory_updated")
    db.commit(); db.refresh(obj)
    return {"id":obj.id,"center_id":obj.center_id,"blood_group":obj.blood_group,"units":obj.units,"updated_at":obj.updated_at}
@app.post("/api/requests", response_model=s.BloodRequestOut, status_code=201)
def create_request(data: s.BloodRequestCreate, db: Session = Depends(get_db), user: m.UserAccount = Depends(get_current_user)):
    obj = m.BloodRequest(**data.model_dump(), user_account_id=user.id if user.role == "patient" else None)
    db.add(obj)
    db.flush()

    message = (
        f"{obj.units} unit(s) of {obj.blood_group} blood requested "
        f"at {obj.hospital}, {obj.city}."
    )

    notify_center_city(
        db, obj.city, "New blood request", message, "new_request"
    )
    notify_admins(db, "New blood request", message, "new_request")
    create_notification(db, "patient", user.id, "Your blood request was received",
                        f"Your request #{obj.id} for {obj.blood_group} blood has been submitted. Status: {obj.status}.",
                        "request_received")

    # Notify available donors with the requested blood group in the same city.
    donors = db.query(m.Donor).filter(
        m.Donor.available == True,
        m.Donor.blood_group == obj.blood_group,
        func.lower(m.Donor.city) == obj.city.lower(),
    ).all()

    for donor in donors:
        create_notification(
            db,
            "donor",
            donor.id,
            "Blood needed near you",
            message,
            "new_request",
        )

    db.commit()
    db.refresh(obj)
    return obj
@app.get("/api/requests",response_model=list[s.BloodRequestOut])
def list_requests(status:str|None=None,city:str|None=None,blood_group:str|None=None,db:Session=Depends(get_db)):
    q=db.query(m.BloodRequest)
    if status: q=q.filter(m.BloodRequest.status==status)
    if city: q=q.filter(func.lower(m.BloodRequest.city)==city.lower())
    if blood_group: q=q.filter(m.BloodRequest.blood_group==blood_group.upper().replace("−","-"))
    return q.order_by(m.BloodRequest.created_at.desc()).all()
@app.get("/api/requests/{request_id}/nearby-donors")
def nearby_donors_for_request(
    request_id: int,
    radius_km: float = Query(25, gt=0, le=500),
    db: Session = Depends(get_db),
):
    blood_request = db.get(m.BloodRequest, request_id)
    if not blood_request:
        raise HTTPException(404, "Blood request not found")

    if blood_request.latitude is None or blood_request.longitude is None:
        raise HTTPException(422, "This blood request has no saved GPS location")

    donors = db.query(m.Donor).filter(
        m.Donor.available == True,
        m.Donor.blood_group == blood_request.blood_group,
        m.Donor.latitude.isnot(None),
        m.Donor.longitude.isnot(None),
    ).all()

    results = []
    request_lat = radians(blood_request.latitude)
    request_lon = radians(blood_request.longitude)

    for donor in donors:
        donor_lat = radians(donor.latitude)
        donor_lon = radians(donor.longitude)

        dlat = donor_lat - request_lat
        dlon = donor_lon - request_lon

        value = (
            sin(dlat / 2) ** 2
            + cos(request_lat) * cos(donor_lat) * sin(dlon / 2) ** 2
        )
        distance = 6371 * 2 * asin(sqrt(min(1, value)))

        if distance <= radius_km:
            results.append({
                "id": donor.id,
                "full_name": donor.full_name,
                "blood_group": donor.blood_group,
                "city": donor.city,
                "distance_km": round(distance, 2),
            })

    return sorted(results, key=lambda item: item["distance_km"])


@app.patch(
    "/api/requests/{request_id}/status",
    response_model=s.BloodRequestOut,
)
def update_request_status(
    request_id: int,
    data: s.RequestStatusUpdate,
    db: Session = Depends(get_db),
):
    if data.status not in {"pending", "matched", "fulfilled", "cancelled"}:
        raise HTTPException(422, "Invalid request status")

    obj = db.get(m.BloodRequest, request_id)
    if not obj:
        raise HTTPException(404, "Request not found")

    old_status = obj.status
    if old_status == data.status:
        return obj

    obj.status = data.status
    message = (
        f"Request #{obj.id} for {obj.blood_group} blood at "
        f"{obj.hospital} changed from {old_status} to {data.status}."
    )

    notify_center_city(
        db, obj.city, "Blood request updated", message, "request_status"
    )
    notify_admins(
        db, "Blood request updated", message, "request_status"
    )
    create_notification(
        db, "patient", obj.id, "Your blood request was updated", message,
        "request_status"
    )

    donors = db.query(m.Donor).filter(
        m.Donor.available == True,
        m.Donor.blood_group == obj.blood_group,
        func.lower(m.Donor.city) == obj.city.lower(),
    ).all()

    for donor in donors:
        create_notification(
            db,
            "donor",
            donor.id,
            "Blood request status updated",
            message,
            "request_status",
        )

    db.commit()
    db.refresh(obj)
    return obj
@app.post(
    "/api/appointments",
    response_model=s.AppointmentOut,
    status_code=201,
)
def create_appointment(
    data: s.AppointmentCreate,
    db: Session = Depends(get_db),
):
    donor = db.get(m.Donor, data.donor_id)
    center = db.get(m.Center, data.center_id)

    if not donor:
        raise HTTPException(404, "Donor not found")
    if not center:
        raise HTTPException(404, "Center not found")
    if data.scheduled_at < datetime.now():
        raise HTTPException(422, "Appointment must be in the future")

    obj = m.Appointment(**data.model_dump())
    db.add(obj)
    db.flush()

    message = (
        f"{donor.full_name} has an appointment at {center.name} "
        f"on {data.scheduled_at.strftime('%d %b %Y, %I:%M %p')}."
    )

    create_notification(
        db, "donor", donor.id, "Appointment booked", message, "appointment"
    )
    create_notification(
        db, "center", center.id, "New appointment", message, "appointment"
    )
    notify_admins(db, "Appointment booked", message, "appointment")

    db.commit()
    db.refresh(obj)
    return obj
@app.get("/api/appointments",response_model=list[s.AppointmentOut])
def list_appointments(donor_id:int|None=None,status:str|None=None,db:Session=Depends(get_db)):
    q=db.query(m.Appointment)
    if donor_id: q=q.filter(m.Appointment.donor_id==donor_id)
    if status: q=q.filter(m.Appointment.status==status)
    return q.order_by(m.Appointment.scheduled_at).all()
@app.patch(
    "/api/appointments/{appointment_id}/cancel",
    response_model=s.AppointmentOut,
)
def cancel_appointment(
    appointment_id: int,
    db: Session = Depends(get_db),
):
    obj = db.get(m.Appointment, appointment_id)

    if not obj:
        raise HTTPException(404, "Appointment not found")
    if obj.status != "booked":
        raise HTTPException(409, "Only booked appointments can be cancelled")

    obj.status = "cancelled"
    donor = db.get(m.Donor, obj.donor_id)
    center = db.get(m.Center, obj.center_id)

    message = (
        f"Appointment #{obj.id} for {donor.full_name} at "
        f"{center.name} has been cancelled."
    )

    create_notification(
        db, "donor", donor.id, "Appointment cancelled", message,
        "appointment_cancelled"
    )
    create_notification(
        db, "center", center.id, "Appointment cancelled", message,
        "appointment_cancelled"
    )
    notify_admins(
        db, "Appointment cancelled", message, "appointment_cancelled"
    )

    db.commit()
    db.refresh(obj)
    return obj
@app.post("/api/donations", response_model=s.DonationOut, status_code=201)
def record_donation(
    data: s.DonationCreate,
    db: Session = Depends(get_db),
):
    donor = db.get(m.Donor, data.donor_id)
    center = db.get(m.Center, data.center_id)

    if not donor:
        raise HTTPException(404, "Donor not found")
    if not center:
        raise HTTPException(404, "Center not found")

    group = data.blood_group.upper().replace("−", "-")
    if group not in s.BLOOD_GROUPS:
        raise HTTPException(422, "Invalid blood group")

    obj = m.Donation(**{
        **data.model_dump(),
        "blood_group": group,
    })
    db.add(obj)
    db.flush()

    message = (
        f"{donor.full_name} donated {data.units} unit(s) of "
        f"{group} blood at {center.name} on {data.donated_on}."
    )

    create_notification(
        db, "donor", donor.id, "Donation recorded", message, "donation"
    )
    create_notification(
        db, "center", center.id, "Donation recorded", message, "donation"
    )
    notify_admins(db, "Donation recorded", message, "donation")

    db.commit()
    db.refresh(obj)
    return obj
@app.get("/api/donations",response_model=list[s.DonationOut])
def list_donations(donor_id:int|None=None,db:Session=Depends(get_db)):
    q=db.query(m.Donation)
    if donor_id: q=q.filter(m.Donation.donor_id==donor_id)
    return q.order_by(m.Donation.donated_on.desc()).all()

@app.get("/api/dashboard")
def dashboard(city:str|None=None,db:Session=Depends(get_db)):
    donors=db.query(m.Donor).filter(m.Donor.available==True)
    centers=db.query(m.Center).filter(m.Center.active==True)
    requests=db.query(m.BloodRequest)
    inv=db.query(m.Inventory).join(m.Center).filter(m.Center.active==True)
    if city:
        donors=donors.filter(func.lower(m.Donor.city)==city.lower()); centers=centers.filter(func.lower(m.Center.city)==city.lower()); requests=requests.filter(func.lower(m.BloodRequest.city)==city.lower()); inv=inv.filter(func.lower(m.Center.city)==city.lower())
    totals={g:0 for g in sorted(s.BLOOD_GROUPS)}
    for group,units in inv.with_entities(m.Inventory.blood_group,func.sum(m.Inventory.units)).group_by(m.Inventory.blood_group).all(): totals[group]=units or 0
    return {"available_donors":donors.count(),"active_centers":centers.count(),"pending_requests":requests.filter(m.BloodRequest.status=="pending").count(),"total_inventory_units":sum(totals.values()),"inventory_by_blood_group":totals}
@app.get("/api/notifications", response_model=list[s.NotificationOut])
def get_notifications(
    recipient_type: str = Query(..., pattern="^(donor|center|admin|patient)$"),
    recipient_id: int = Query(..., ge=1),
    unread_only: bool = False,
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
):
    query = db.query(m.Notification).filter(
        m.Notification.recipient_type == recipient_type,
        m.Notification.recipient_id == recipient_id,
    )

    if unread_only:
        query = query.filter(m.Notification.is_read == False)

    return query.order_by(
        m.Notification.created_at.desc()
    ).limit(limit).all()


@app.get("/api/notifications/unread-count")
def get_unread_count(
    recipient_type: str = Query(..., pattern="^(donor|center|admin|patient)$"),
    recipient_id: int = Query(..., ge=1),
    db: Session = Depends(get_db),
):
    count = db.query(m.Notification).filter(
        m.Notification.recipient_type == recipient_type,
        m.Notification.recipient_id == recipient_id,
        m.Notification.is_read == False,
    ).count()

    return {"unread_count": count}


@app.patch("/api/notifications/{notification_id}/read")
def mark_notification_read(
    notification_id: int,
    recipient_type: str = Query(..., pattern="^(donor|center|admin|patient)$"),
    recipient_id: int = Query(..., ge=1),
    db: Session = Depends(get_db),
):
    notification = db.query(m.Notification).filter(
        m.Notification.id == notification_id,
        m.Notification.recipient_type == recipient_type,
        m.Notification.recipient_id == recipient_id,
    ).first()

    if not notification:
        raise HTTPException(404, "Notification not found")

    notification.is_read = True
    db.commit()

    return {"message": "Notification marked as read"}


@app.patch("/api/notifications/read-all")
def mark_all_notifications_read(
    recipient_type: str = Query(..., pattern="^(donor|center|admin|patient)$"),
    recipient_id: int = Query(..., ge=1),
    db: Session = Depends(get_db),
):
    db.query(m.Notification).filter(
        m.Notification.recipient_type == recipient_type,
        m.Notification.recipient_id == recipient_id,
        m.Notification.is_read == False,
    ).update(
        {"is_read": True},
        synchronize_session=False,
    )

    db.commit()
    return {"message": "All notifications marked as read"}

import json
import os
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from .database import get_db
from . import models as m
from .auth import get_current_user

router = APIRouter(prefix="/api/push", tags=["Push notifications"])

class PushTokenInput(BaseModel):
    token: str = Field(min_length=20, max_length=512)


def _firebase_app():
    raw = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
    if not raw:
        return None
    import firebase_admin
    from firebase_admin import credentials
    try:
        return firebase_admin.get_app()
    except ValueError:
        info = json.loads(raw)
        return firebase_admin.initialize_app(credentials.Certificate(info))


@router.post("/register")
def register_push_token(data: PushTokenInput, user: m.UserAccount = Depends(get_current_user), db: Session = Depends(get_db)):
    existing = db.query(m.PushSubscription).filter(m.PushSubscription.token == data.token).first()
    if existing:
        existing.user_account_id = user.id
    else:
        db.add(m.PushSubscription(user_account_id=user.id, token=data.token))
    db.commit()
    return {"message": "This device is registered for push notifications."}


@router.post("/unregister")
def unregister_push_token(data: PushTokenInput, user: m.UserAccount = Depends(get_current_user), db: Session = Depends(get_db)):
    db.query(m.PushSubscription).filter(m.PushSubscription.token == data.token, m.PushSubscription.user_account_id == user.id).delete(synchronize_session=False)
    db.commit()
    return {"message": "Push notifications disabled for this device."}


def send_push_for_notification(db: Session, notification: m.Notification):
    try:
        app = _firebase_app()
        if app is None:
            return
        from firebase_admin import messaging
        accounts = db.query(m.UserAccount)
        if notification.recipient_type == "admin":
            accounts = accounts.filter(m.UserAccount.role == "admin")
        elif notification.recipient_type == "donor":
            accounts = accounts.filter(m.UserAccount.role == "donor", m.UserAccount.donor_id == notification.recipient_id)
        elif notification.recipient_type == "center":
            accounts = accounts.filter(m.UserAccount.role == "center", m.UserAccount.center_id == notification.recipient_id)
        elif notification.recipient_type == "patient":
            request = db.get(m.BloodRequest, notification.recipient_id)
            if not request or not request.user_account_id:
                return
            accounts = accounts.filter(m.UserAccount.id == request.user_account_id)
        else:
            return
        account_ids = [row.id for row in accounts.all()]
        if not account_ids:
            return
        tokens = [row.token for row in db.query(m.PushSubscription).filter(m.PushSubscription.user_account_id.in_(account_ids)).all()]
        for token in tokens:
            try:
                messaging.send(messaging.Message(
                    notification=messaging.Notification(title=notification.title, body=notification.message),
                    data={"notification_id": str(notification.id), "notification_type": notification.notification_type},
                    token=token,
                ), app=app)
            except Exception as send_error:
                print(f"FCM token delivery failed: {send_error}")
                if "registration-token-not-registered" in str(send_error).lower() or "invalid-registration-token" in str(send_error).lower():
                    db.query(m.PushSubscription).filter(m.PushSubscription.token == token).delete(synchronize_session=False)
    except Exception as exc:
        print(f"FCM initialization/delivery failed: {exc}")

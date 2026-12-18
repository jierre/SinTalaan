from datetime import datetime
import logging
import uuid

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.contrib import messages
from django.utils import timezone
from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
import requests

logger = logging.getLogger(__name__)

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
]
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
GOOGLE_AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
GOOGLE_REVOKE_URI = "https://oauth2.googleapis.com/revoke"


def _is_configured_value(value):
    val = (value or "").strip()
    return bool(val) and not val.startswith("REPLACE_WITH_")


def _get_fernet():
    key = (getattr(settings, "GOOGLE_TOKEN_ENCRYPTION_KEY", "") or "").strip()
    if not _is_configured_value(key):
        return None
    try:
        return Fernet(key.encode("utf-8"))
    except Exception:
        return None


def is_google_oauth_configured():
    return (
        _is_configured_value(getattr(settings, "GOOGLE_CLIENT_ID", ""))
        and _is_configured_value(getattr(settings, "GOOGLE_CLIENT_SECRET", ""))
        and _is_configured_value(getattr(settings, "GOOGLE_REDIRECT_URI", ""))
        and _get_fernet() is not None
    )


def encrypt_refresh_token(raw_token):
    if not raw_token:
        return ""
    fernet = _get_fernet()
    if fernet is None:
        raise ValueError("GOOGLE_TOKEN_ENCRYPTION_KEY is not configured or invalid.")
    return fernet.encrypt(raw_token.encode("utf-8")).decode("utf-8")


def decrypt_refresh_token(encrypted_token):
    if not encrypted_token:
        return ""
    fernet = _get_fernet()
    if fernet is None:
        return ""
    try:
        return fernet.decrypt(encrypted_token.encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError):
        return ""


def build_google_oauth_flow(code_verifier=None):
    client_config = {
        "web": {
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "auth_uri": GOOGLE_AUTH_URI,
            "token_uri": GOOGLE_TOKEN_URI,
            "redirect_uris": [settings.GOOGLE_REDIRECT_URI],
        }
    }
    flow = Flow.from_client_config(
        client_config,
        scopes=GOOGLE_SCOPES,
        redirect_uri=settings.GOOGLE_REDIRECT_URI,
    )
    if code_verifier and hasattr(flow, "code_verifier"):
        flow.code_verifier = code_verifier
    return flow


def get_professor_credentials(professor):
    if not professor or not getattr(professor, "google_refresh_token", None):
        return None
    refresh_token = decrypt_refresh_token(professor.google_refresh_token)
    if not refresh_token:
        return None
    return Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri=GOOGLE_TOKEN_URI,
        client_id=settings.GOOGLE_CLIENT_ID,
        client_secret=settings.GOOGLE_CLIENT_SECRET,
        scopes=GOOGLE_SCOPES,
    )


def revoke_professor_token(professor):
    refresh_token = decrypt_refresh_token(getattr(professor, "google_refresh_token", "") or "")
    if not refresh_token:
        return
    try:
        requests.post(GOOGLE_REVOKE_URI, params={"token": refresh_token}, timeout=5)
    except Exception as exc:
        logger.warning("Best-effort Google token revocation failed: %s", exc)


def _clear_invalid_professor_token(professor):
    from .models import User

    User.objects.filter(id=professor.id).update(
        google_refresh_token=None,
        google_connected_email=None,
        google_connected_at=None,
    )


def _extract_meet_url(event_payload):
    if not isinstance(event_payload, dict):
        return ""
    hangout = (event_payload.get("hangoutLink") or "").strip()
    if hangout:
        return hangout
    conf_data = event_payload.get("conferenceData") or {}
    for entry in conf_data.get("entryPoints") or []:
        if entry.get("entryPointType") == "video" and entry.get("uri"):
            return entry["uri"].strip()
    return ""


def _build_event_body(appointment):
    from .models import Appointment

    tz = timezone.get_current_timezone()
    start_dt = timezone.make_aware(datetime.combine(appointment.date, appointment.start_time), tz)
    end_dt = timezone.make_aware(datetime.combine(appointment.date, appointment.end_time), tz)

    student_label = appointment.student.display_identity
    ref_code = f"APT-{appointment.id}"
    description_lines = [
        f"Ref: {ref_code}",
        f"Student: {student_label}",
        f"Topic: {appointment.purpose or 'Academic Consultation'}",
    ]
    if appointment.display_location:
        description_lines.append(f"Location: {appointment.display_location}")
    if appointment.meeting_link:
        description_lines.append(f"Meeting Link: {appointment.meeting_link}")

    body = {
        "summary": f"SINTALAAN Consultation: {student_label}",
        "description": "\n".join(description_lines),
        "start": {"dateTime": start_dt.isoformat()},
        "end": {"dateTime": end_dt.isoformat()},
    }
    if appointment.display_location:
        body["location"] = appointment.display_location
    if getattr(appointment.student, "email", ""):
        body["attendees"] = [{"email": appointment.student.email}]

    needs_meet = (
        appointment.modality == Appointment.Modality.ONLINE
        and not (appointment.meeting_link or "").strip()
    )
    if needs_meet:
        body["conferenceData"] = {
            "createRequest": {
                "requestId": str(uuid.uuid4()),
                "conferenceSolutionKey": {"type": "hangoutsMeet"},
            }
        }
    return body, needs_meet


def _flash_sync_warning(request, message_text):
    if request is not None:
        try:
            messages.warning(request, message_text)
        except Exception:
            pass


def sync_appointment_created_or_updated(appointment_id, request=None):
    from .models import Appointment

    if not is_google_oauth_configured():
        return

    appointment = (
        Appointment.objects.select_related("professor", "student", "slot")
        .filter(id=appointment_id)
        .first()
    )
    if not appointment or not appointment.professor.google_refresh_token:
        return

    creds = get_professor_credentials(appointment.professor)
    if creds is None:
        _clear_invalid_professor_token(appointment.professor)
        _flash_sync_warning(
            request,
            "Google Calendar connection expired or invalid. Please reconnect in Manage Availability.",
        )
        return

    body, needs_meet = _build_event_body(appointment)
    conf_version = 1 if needs_meet else 0

    try:
        service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        event = None
        if appointment.google_event_id:
            try:
                event = (
                    service.events()
                    .patch(
                        calendarId="primary",
                        eventId=appointment.google_event_id,
                        body=body,
                        conferenceDataVersion=conf_version,
                    )
                    .execute()
                )
            except HttpError as exc:
                status_code = getattr(exc.resp, "status", None)
                if status_code not in (404, 410):
                    raise
                event = None

        if event is None:
            event = (
                service.events()
                .insert(
                    calendarId="primary",
                    body=body,
                    conferenceDataVersion=conf_version,
                )
                .execute()
            )

        update_fields = {}
        if event.get("id") and event.get("id") != appointment.google_event_id:
            update_fields["google_event_id"] = event["id"]
        if not (appointment.meeting_link or "").strip():
            meet_url = _extract_meet_url(event)
            if meet_url:
                update_fields["meeting_link"] = meet_url
        if update_fields:
            Appointment.objects.filter(id=appointment.id).update(**update_fields)
    except RefreshError as exc:
        logger.warning("Google Calendar refresh error for professor %s: %s", appointment.professor_id, exc)
        _clear_invalid_professor_token(appointment.professor)
        _flash_sync_warning(
            request,
            "Google Calendar authorization expired and was disconnected. Reconnect in Manage Availability.",
        )
    except Exception as exc:
        logger.warning("Google Calendar sync error for appointment %s: %s", appointment_id, exc)
        _flash_sync_warning(
            request,
            "Consultation saved, but Google Calendar sync could not be completed right now.",
        )


def sync_appointment_deleted(appointment_id, request=None):
    from .models import Appointment

    if not is_google_oauth_configured():
        return

    appointment = (
        Appointment.objects.select_related("professor")
        .filter(id=appointment_id)
        .first()
    )
    if not appointment or not appointment.google_event_id:
        return
    if not appointment.professor.google_refresh_token:
        Appointment.objects.filter(id=appointment.id).update(google_event_id=None)
        return

    creds = get_professor_credentials(appointment.professor)
    if creds is None:
        _clear_invalid_professor_token(appointment.professor)
        Appointment.objects.filter(id=appointment.id).update(google_event_id=None)
        return

    try:
        service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        try:
            service.events().delete(
                calendarId="primary",
                eventId=appointment.google_event_id,
            ).execute()
        except HttpError as exc:
            status_code = getattr(exc.resp, "status", None)
            if status_code not in (404, 410):
                raise
        Appointment.objects.filter(id=appointment.id).update(google_event_id=None)
    except RefreshError as exc:
        logger.warning("Google Calendar refresh error during delete for professor %s: %s", appointment.professor_id, exc)
        _clear_invalid_professor_token(appointment.professor)
        _flash_sync_warning(
            request,
            "Google Calendar authorization expired and was disconnected. Reconnect in Manage Availability.",
        )
    except Exception as exc:
        logger.warning("Google Calendar delete sync error for appointment %s: %s", appointment_id, exc)
        _flash_sync_warning(
            request,
            "Consultation updated, but removing the Google Calendar event failed.",
        )

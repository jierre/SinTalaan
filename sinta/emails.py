import html
import json
import urllib.request
from django.conf import settings


BREVO_ENDPOINT = "https://api.brevo.com/v3/smtp/email"


def send_brevo_otp_email(to_email, first_name, code):
    """Send a 6-digit verification OTP via Brevo HTTPS API or stdout in local dev."""
    api_key = getattr(settings, "BREVO_API_KEY", "")
    sender_email = getattr(settings, "BREVO_SENDER_EMAIL", "")
    sender_name = getattr(settings, "BREVO_SENDER_NAME", "SinTalaan PUP Portal")

    if not api_key or not sender_email:
        print(f"[DEV OTP] Recipient: {to_email} | Code: {code}")
        return

    recipient_name = (first_name or "Iskolar").strip() or "Iskolar"
    escaped_name = html.escape(recipient_name)
    escaped_code = html.escape(str(code))

    subject = "SinTalaan Verification Code"
    text_content = (
        f"Hello {recipient_name},\n\n"
        f"Your SinTalaan verification code is: {code}\n\n"
        f"This code expires in 10 minutes. If you did not request this, please ignore this email.\n\n"
        f"- {sender_name}"
    )
    html_content = (
        '<!DOCTYPE html>'
        '<html lang="en">'
        '<body style="margin:0;padding:24px;background-color:#FAF7F2;font-family:Arial,sans-serif;color:#141413;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="max-width:480px;margin:0 auto;background:#FFFFFF;border:1px solid #D6D3CD;border-top:4px solid #800000;">'
        '<tr><td style="padding:28px 28px 20px;">'
        '<div style="font-size:11px;font-weight:700;letter-spacing:0.12em;text-transform:uppercase;color:#800000;margin-bottom:8px;">'
        'PUP SINTALAAN PORTAL</div>'
        '<h1 style="margin:0 0 12px;font-size:22px;font-weight:600;color:#141413;">Verify Your Email</h1>'
        f'<p style="margin:0 0 18px;font-size:14px;line-height:1.5;color:#52525B;">Hello {escaped_name}, enter the 6-digit verification code below to complete your student registration:</p>'
        '<div style="margin:0 0 18px;padding:16px;background:#FAF7F2;border:1px solid #D6D3CD;text-align:center;'
        'font-family:monospace;font-size:28px;font-weight:700;letter-spacing:0.3em;color:#800000;">'
        f'{escaped_code}</div>'
        '<p style="margin:0;font-size:12px;line-height:1.5;color:#71717A;">This code expires in 10 minutes. If you did not request an account, you may disregard this message.</p>'
        '</td></tr>'
        '<tr><td style="padding:12px 28px;background:#4A0404;color:#FAF7F2;font-size:11px;letter-spacing:0.08em;text-transform:uppercase;">'
        'Polytechnic University of the Philippines &middot; Sta. Mesa</td></tr>'
        '</table></body></html>'
    )

    payload = {
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": to_email, "name": recipient_name}],
        "subject": subject,
        "textContent": text_content,
        "htmlContent": html_content,
    }

    req = urllib.request.Request(
        BREVO_ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "api-key": api_key,
            "accept": "application/json",
            "content-type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        resp.read()

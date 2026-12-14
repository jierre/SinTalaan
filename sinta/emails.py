import html
import json
import urllib.request
from django.conf import settings


BREVO_ENDPOINT = "https://api.brevo.com/v3/smtp/email"


def _send_brevo_code_email(
    to_email,
    first_name,
    code,
    subject,
    heading,
    intro_text,
    footer_note,
    dev_label,
):
    """Send a 6-digit OTP email via Brevo HTTPS API or stdout in local dev."""
    api_key = getattr(settings, "BREVO_API_KEY", "")
    sender_email = getattr(settings, "BREVO_SENDER_EMAIL", "")
    sender_name = getattr(settings, "BREVO_SENDER_NAME", "SinTalaan PUP Portal")

    if not api_key or not sender_email:
        print(f"[{dev_label}] Recipient: {to_email} | Code: {code}")
        return

    recipient_name = (first_name or "Iskolar").strip() or "Iskolar"
    escaped_name = html.escape(recipient_name)
    escaped_heading = html.escape(heading)
    escaped_intro = html.escape(intro_text)
    escaped_footer = html.escape(footer_note)
    escaped_code = html.escape(str(code))

    text_content = (
        f"Hello {recipient_name},\n\n"
        f"{intro_text}\n\n"
        f"Your 6-digit code is: {code}\n\n"
        f"{footer_note}\n\n"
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
        f'<h1 style="margin:0 0 12px;font-size:22px;font-weight:600;color:#141413;">{escaped_heading}</h1>'
        f'<p style="margin:0 0 18px;font-size:14px;line-height:1.5;color:#52525B;">Hello {escaped_name}, {escaped_intro}</p>'
        '<div style="margin:0 0 18px;padding:16px;background:#FAF7F2;border:1px solid #D6D3CD;text-align:center;'
        'font-family:monospace;font-size:28px;font-weight:700;letter-spacing:0.3em;color:#800000;">'
        f'{escaped_code}</div>'
        f'<p style="margin:0;font-size:12px;line-height:1.5;color:#71717A;">{escaped_footer}</p>'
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


def send_brevo_otp_email(to_email, first_name, code):
    """Send a 6-digit registration verification OTP via Brevo HTTPS API or stdout."""
    _send_brevo_code_email(
        to_email=to_email,
        first_name=first_name,
        code=code,
        subject="SinTalaan Verification Code",
        heading="Verify Your Email",
        intro_text="enter the 6-digit verification code below to complete your student registration:",
        footer_note="This code expires in 10 minutes. If you did not request an account, you may disregard this message.",
        dev_label="DEV OTP",
    )


def send_brevo_password_reset_email(to_email, first_name, code):
    """Send a 6-digit password reset OTP via Brevo HTTPS API or stdout."""
    _send_brevo_code_email(
        to_email=to_email,
        first_name=first_name,
        code=code,
        subject="SinTalaan — Password Reset Code",
        heading="Reset Your Password",
        intro_text="enter the 6-digit password reset code below to continue recovering your SinTalaan account:",
        footer_note="This code expires in 10 minutes. If you did not request a password reset, you may safely ignore this email.",
        dev_label="DEV RESET OTP",
    )


def send_faculty_onboarding_email(
    professor_user,
    temp_password,
    assigned_college,
    assigned_room,
    login_url,
):
    """Send faculty onboarding credentials via Brevo HTTPS API or stdout in local dev."""
    api_key = getattr(settings, "BREVO_API_KEY", "")
    sender_email = getattr(settings, "BREVO_SENDER_EMAIL", "")
    sender_name = getattr(settings, "BREVO_SENDER_NAME", "SinTalaan PUP Portal")

    to_email = (getattr(professor_user, "email", "") or "").strip()
    full_name = (professor_user.get_full_name() or professor_user.username or "Faculty Member").strip()

    if not api_key or not sender_email:
        print(
            f"[DEV FACULTY ONBOARDING] Recipient: {to_email} | Name: {full_name} "
            f"| College: {assigned_college} | Room: {assigned_room} | TempPass: {temp_password}"
        )
        return

    esc_name = html.escape(full_name)
    esc_email = html.escape(to_email)
    esc_college = html.escape(str(assigned_college or "Unassigned"))
    esc_room = html.escape(str(assigned_room or "Main Bldg. Rm. S-304"))
    esc_pass = html.escape(str(temp_password))
    esc_url = html.escape(str(login_url), quote=True)

    text_content = (
        f"Hello Prof. {full_name},\n\n"
        f"Your SINTALAAN Faculty Portal account has been provisioned.\n\n"
        f"PUP Login Email: {to_email}\n"
        f"College / Department: {assigned_college}\n"
        f"Default Consultation Room: {assigned_room}\n"
        f"Temporary Password: {temp_password}\n\n"
        f"Sign in to the Faculty Portal: {login_url}\n\n"
        f"Please change your temporary password immediately after signing in.\n\n"
        f"- {sender_name}"
    )

    html_content = (
        '<!DOCTYPE html>'
        '<html lang="en">'
        '<body style="margin:0;padding:24px;background-color:#F3EFEA;font-family:Arial,sans-serif;color:#141413;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="max-width:540px;margin:0 auto;background:#FBF7F6;border:1px solid #D6D3CD;border-radius:12px;overflow:hidden;">'
        '<tr><td style="padding:20px 28px;background:#3E0406;">'
        '<div style="font-family:monospace;font-size:11px;font-weight:700;letter-spacing:0.12em;color:#F4C430;text-transform:uppercase;">'
        'SINTALAAN // FACULTY ONBOARDING</div>'
        '<div style="margin-top:6px;font-family:Georgia,serif;font-size:22px;font-weight:700;color:#FFFFFF;">'
        'Welcome to the Faculty Portal</div>'
        '</td></tr>'
        '<tr><td style="padding:28px;">'
        f'<h1 style="margin:0 0 12px;font-family:Georgia,serif;font-size:20px;font-weight:700;color:#141413;">Hello Prof. {esc_name},</h1>'
        '<p style="margin:0 0 18px;font-size:14px;line-height:1.55;color:#44403C;">'
        'Your SINTALAAN Faculty Portal account is ready. Use the credentials below to sign in and manage your advising schedule.</p>'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="margin:0 0 20px;background:#FFFFFF;border:1px solid #D6D3CD;border-radius:8px;padding:14px 16px;font-family:monospace;font-size:13px;color:#141413;">'
        '<tr><td style="padding:5px 0;color:#78716C;width:44%;">Full Name</td>'
        f'<td style="padding:5px 0;font-weight:700;">{esc_name}</td></tr>'
        '<tr><td style="padding:5px 0;color:#78716C;">PUP Login Email</td>'
        f'<td style="padding:5px 0;font-weight:700;">{esc_email}</td></tr>'
        '<tr><td style="padding:5px 0;color:#78716C;">College / Dept</td>'
        f'<td style="padding:5px 0;font-weight:700;">{esc_college}</td></tr>'
        '<tr><td style="padding:5px 0;color:#78716C;">Consultation Room</td>'
        f'<td style="padding:5px 0;font-weight:700;">{esc_room}</td></tr>'
        '<tr><td style="padding:5px 0;color:#78716C;">Temporary Password</td>'
        f'<td style="padding:5px 0;font-weight:700;color:#8C0000;">{esc_pass}</td></tr>'
        '</table>'
        '<div style="margin:0 0 18px;">'
        f'<a href="{esc_url}" style="display:inline-block;background:#8C0000;color:#FFFFFF;text-decoration:none;'
        'font-family:Arial,sans-serif;font-size:13px;font-weight:700;padding:12px 22px;border-radius:8px;">'
        'Sign In to Faculty Portal</a></div>'
        '<p style="margin:0;font-size:12px;line-height:1.5;color:#78716C;">'
        'Security reminder: Please change your temporary password immediately after signing in.</p>'
        '</td></tr>'
        '<tr><td style="padding:12px 28px;background:#3E0406;color:#FAF7F2;font-size:11px;letter-spacing:0.08em;text-transform:uppercase;">'
        'Polytechnic University of the Philippines &middot; Sta. Mesa</td></tr>'
        '</table></body></html>'
    )

    payload = {
        "sender": {"name": sender_name, "email": sender_email},
        "to": [{"email": to_email, "name": full_name}],
        "subject": "SINTALAAN Faculty Portal — Your Account Credentials",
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

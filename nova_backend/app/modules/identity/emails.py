"""identity · the account emails: subject, plain text and HTML, in en or ar.

Pure functions, so the wording is tested without a mail server. Kept short and
free of tracking: a security email that looks like marketing gets ignored.
"""

from dataclasses import dataclass
from html import escape


@dataclass(frozen=True)
class EmailContent:
    subject: str
    text: str
    html: str


def _html(paragraphs: list[str], *, rtl: bool, link: str | None = None, label: str = "") -> str:
    direction = "rtl" if rtl else "ltr"
    body = "".join(f"<p>{escape(p)}</p>" for p in paragraphs)
    if link:
        body += (
            f'<p><a href="{escape(link, quote=True)}" '
            'style="display:inline-block;padding:10px 18px;background:#ff3d00;'
            'color:#ffffff;border-radius:8px;text-decoration:none;font-weight:600">'
            f"{escape(label)}</a></p>"
        )
    return (
        f'<!doctype html><html dir="{direction}"><body style="font-family:system-ui,'
        f'sans-serif;color:#111;line-height:1.5;max-width:520px">{body}</body></html>'
    )


def password_reset_email(*, name: str, link: str, ttl_minutes: int, locale: str) -> EmailContent:
    if locale == "ar":
        lines = [
            f"مرحباً {name}،",
            "طلب أحدهم إعادة تعيين كلمة المرور لحسابك في نوفيرا.",
            f"الرابط صالح لمدة {ttl_minutes} دقيقة ولمرة واحدة فقط.",
            "إذا لم تطلب ذلك فتجاهل هذه الرسالة، ولن يتغير شيء.",
        ]
        label = "إعادة تعيين كلمة المرور"
        subject = "إعادة تعيين كلمة المرور في نوفيرا"
    else:
        lines = [
            f"Hi {name},",
            "Someone asked to reset the password for your Nuvyra account.",
            f"The link works once and expires in {ttl_minutes} minutes.",
            "If this wasn't you, ignore this email and nothing will change.",
        ]
        label = "Reset password"
        subject = "Reset your Nuvyra password"
    text = "\n\n".join([*lines[:2], f"{label}: {link}", *lines[2:]])
    return EmailContent(subject, text, _html(lines, rtl=locale == "ar", link=link, label=label))


def password_changed_email(*, name: str, locale: str) -> EmailContent:
    if locale == "ar":
        lines = [
            f"مرحباً {name}،",
            "تم تغيير كلمة المرور لحسابك في نوفيرا، وتم تسجيل خروجك من جميع الأجهزة.",
            "إذا لم تقم بذلك، فاطلب إعادة تعيين كلمة المرور فوراً وتواصل مع الدعم.",
        ]
        subject = "تم تغيير كلمة المرور في نوفيرا"
    else:
        lines = [
            f"Hi {name},",
            "The password for your Nuvyra account was just changed, "
            "and every device was signed out.",
            "If this wasn't you, reset your password straight away and contact support.",
        ]
        subject = "Your Nuvyra password was changed"
    return EmailContent(subject, "\n\n".join(lines), _html(lines, rtl=locale == "ar"))

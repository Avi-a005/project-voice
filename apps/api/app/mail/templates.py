"""Message bodies. Every message has a plain-text part; HTML is a simple copy of it."""

from __future__ import annotations

from html import escape

from app.core.brand import PRODUCT_NAME
from app.mail import Mail


def _html(paragraphs: list[str], link: tuple[str, str] | None = None) -> str:
    body = "".join(f"<p>{escape(p)}</p>" for p in paragraphs)
    if link:
        label, url = link
        body += (
            f'<p><a href="{escape(url, quote=True)}" style="display:inline-block;padding:10px 16px;'
            'background:#111827;color:#ffffff;border-radius:6px;text-decoration:none">'
            f"{escape(label)}</a></p>"
            f'<p style="color:#6b7280;font-size:12px">Or open this link: {escape(url)}</p>'
        )
    return (
        '<div style="font-family:system-ui,sans-serif;font-size:14px;line-height:1.5;'
        f'color:#111827;max-width:520px">{body}</div>'
    )


def invitation(
    to: str, inviter: str, workspace: str, role: str, url: str, expires_days: int
) -> Mail:
    lines = [
        f'{inviter} invited you to join the workspace "{workspace}" on {PRODUCT_NAME} as {role}.',
        f"The invitation expires in {expires_days} days. If you did not expect it, ignore "
        "this email.",
    ]
    return Mail(
        to=to,
        subject=f"{inviter} invited you to {workspace} on {PRODUCT_NAME}",
        text="\n\n".join([lines[0], f"Accept the invitation: {url}", lines[1]]),
        html=_html(lines, ("Accept invitation", url)),
    )


def password_reset(to: str, url: str, minutes: int) -> Mail:
    lines = [
        f"Someone asked to reset the password of your {PRODUCT_NAME} account.",
        f"The link works once and expires in {minutes} minutes. If it was not you, ignore "
        "this email: your password stays the same.",
    ]
    return Mail(
        to=to,
        subject=f"Reset your {PRODUCT_NAME} password",
        text="\n\n".join([lines[0], f"Choose a new password: {url}", lines[1]]),
        html=_html(lines, ("Choose a new password", url)),
    )


def webhook_disabled(to: str, workspace: str, url: str, reason: str, settings_url: str) -> Mail:
    lines = [
        f'A webhook of the workspace "{workspace}" was turned off: {url}',
        reason,
        "Fix the receiving server, then turn the webhook on again in Settings > Webhooks. "
        "Events that happened while it was off are not sent.",
    ]
    return Mail(
        to=to,
        subject=f"{workspace}: webhook turned off after repeated failures",
        text="\n\n".join([*lines, f"Open webhook settings: {settings_url}"]),
        html=_html(lines, ("Open webhook settings", settings_url)),
    )


def budget_alert(
    to: str, workspace: str, percent: int, used: str, limit: str, hard_limit: bool, url: str
) -> Mail:
    after = (
        "New conversations and calls are refused while the limit is reached."
        if hard_limit
        else "Conversations and calls keep working: the limit only sends alerts."
    )
    lines = [
        f'The workspace "{workspace}" reached {percent}% of a monthly limit: {used} of {limit}.',
        after + " See the details in Analytics.",
    ]
    return Mail(
        to=to,
        subject=f"{workspace}: {percent}% of the monthly limit used",
        text="\n\n".join([*lines, f"Open Analytics: {url}"]),
        html=_html(lines, ("Open Analytics", url)),
    )

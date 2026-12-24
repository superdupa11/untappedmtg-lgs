import asyncio
import mailtrap as mt
import API.handlers.config as cf


# Every email here is either required or optional. Required ones (sign-up codes) use _send and
# always go out. Optional ones use _send_optional and go only to players whose
# Players.OptionalEmails is on, checked by the caller, and carry a way to turn them off. None send
# today: wishlist alerts, the only one, went with the Shop on 2026-11-16 (git tag
# archive/inventory-orders).
#
# Adding an email? Confirm with the project owner which category it belongs in before wiring it.
# Account, security and order emails are usually required; alerts, digests and news optional. The
# switch is labelled "wishlist alerts" today, so a different kind of optional email also needs a
# decision on sharing that switch or getting its own. This store's switch covers only this
# store's emails: Central and other stores have their own.

def _send(to_email: str, subject: str, body: str, headers: dict | None = None) -> None:
    config = cf.load_config("Server-Info")
    key = config.get("mailtrap_key")
    sender_email = config.get("mailtrap_sender", "noreply@mtgstats.local")
    sender_name = config.get("mailtrap_sender_name", "MTG Stats Tracker")
    mail = mt.Mail(
        sender=mt.Address(email=sender_email, name=sender_name),
        to=[mt.Address(email=to_email)],
        subject=subject,
        text=body,
        category="Transactional",
        headers=headers,
    )
    mt.MailtrapClient(token=key).send(mail)


async def _send_optional(to_email: str, subject: str, body: str, unsubscribe_url: str | None) -> None:
    """With a link (central_signing.unsubscribe_url, this store's page on Central), the footer
    links it and the RFC 8058 headers give mail apps their own one-click Unsubscribe button. A
    store that isn't connected to Central has no public page, so the footer says where the switch
    is here instead."""
    store = cf.get_store_name()
    if unsubscribe_url:
        body += (f"\n\n—\nDon't want wishlist alerts from {store}? Turn them off here:\n{unsubscribe_url}\n"
                 f"Sign-up codes and order emails still come either way.")
        headers = {"List-Unsubscribe": f"<{unsubscribe_url}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"}
    else:
        body += (f"\n\n—\nDon't want wishlist alerts from {store}? Untick \"Email me when a card on my wishlist "
                 f"comes in stock\" when you edit your player here.")
        headers = None
    await asyncio.to_thread(_send, to_email, subject, body, headers)


async def send_verification_email(to_email: str, username: str, code: str) -> None:
    body = (
        f"Hi {username},\n\n"
        f"Your MTG Stats Tracker verification code is:\n\n"
        f"    {code}\n\n"
        f"This code expires in 15 minutes.\n\n"
        f"If you did not request this, you can ignore this email."
    )
    await asyncio.to_thread(_send, to_email, "Verify your MTG Stats account", body)


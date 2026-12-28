"""Printable QR codes for events (Tududi 504). Each opens its event's page on this store's site, where a
player RSVPs. Every date of a weekly event is its own event, so each has its own code.

A printed code can't be corrected, so it uses the site address saved in Server Settings (site_url) over
the one staff happen to be on, which may be localhost or an address no phone can open. No database here.
"""
import base64
import io
import ipaddress
from urllib.parse import urlsplit

import qrcode
from qrcode.image.svg import SvgPathFillImage

from API.handlers.event_view import date_label
from API.handlers.logs import Logging
from API.handlers.tournaments import limited_label


logger = Logging()

# Endings that only a store's own network resolves.
_LOCAL_ENDINGS = ('.local', '.lan', '.home', '.internal', '.home.arpa')


def _ip(host: str):
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def only_this_computer(url: str) -> bool:
    """Whether an address, such as localhost, opens nothing on anyone else's device."""
    host = (urlsplit(url).hostname or '').rstrip('.')
    ip = _ip(host)
    return host == 'localhost' or host.endswith('.localhost') or bool(ip and (ip.is_loopback or ip.is_unspecified))


def only_on_network(url: str) -> bool:
    """Whether an address plainly works only on the store's own network. A normal domain name can be
    like that too, which nothing here can tell: that's what the site_wifi setting is for."""
    host = (urlsplit(url).hostname or '').rstrip('.')
    ip = _ip(host)
    return ip.is_private if ip else '.' not in host or host.endswith(_LOCAL_ENDINGS)


def check_site_url(value: str) -> str:
    """The site address as it's saved: 'https://stats.example.com', with no slash at the end. '' clears it."""
    value = value.strip().rstrip('/')
    if not value:
        return ''
    try:
        parts = urlsplit(value)
        parts.port  # raises for a port that isn't a number
    except ValueError:
        raise ValueError("That isn't a web address")
    if parts.scheme not in ('http', 'https') or not parts.hostname or any(c.isspace() for c in value):
        raise ValueError("Enter the whole address, starting with http:// or https://")
    if parts.path or parts.query or parts.fragment or parts.username:
        raise ValueError("Enter only the site's address, with nothing after the name, such as https://stats.example.com")
    if only_this_computer(value):
        raise ValueError("That address only works on the server itself. Enter the one players' phones can open.")
    return value


def site(settings: dict, current_url: str) -> dict:
    """Where the codes point. settings: [Server-Info]. current_url: the address staff are on, used until
    one is saved. 'wifi' is what the printed page says about the store's Wi-Fi, or None."""
    try:
        saved = check_site_url(str(settings.get('site_url') or ''))
    except ValueError as exc:  # only possible from .env, which isn't checked when it's set
        logger.error(f"Event QR codes | SERVER_INFO_SITE_URL isn't usable: {exc}")
        saved = ''
    url = saved or current_url.rstrip('/')
    network = str(settings.get('site_wifi') or '').strip()
    wifi = f"First, join our Wi-Fi: {network}" if network else "First, join the store's Wi-Fi" if only_on_network(url) else None
    return {'url': url, 'saved': bool(saved), 'dead': only_this_computer(url), 'wifi': wifi}


def qr_image(text: str) -> str:
    """A QR code as a data: URL. SVG, so it prints sharp at any size."""
    out = io.BytesIO()
    qrcode.make(text, image_factory=SvgPathFillImage).save(out)
    return "data:image/svg+xml;base64," + base64.b64encode(out.getvalue()).decode()


def sheet(event: dict, site_url: str) -> dict:
    """One printed page. event: a row of tournaments.list_tournaments()."""
    url = f"{site_url}/events/{event['tournamentId']}"
    return {
        'name': event['name'], 'when': date_label(event['startDate'], event['startTime']),
        'details': ' · '.join(x for x in (limited_label(event), event['gameFormatName']) if x),
        'url': url, 'typed': url.split('://', 1)[1], 'qr': qr_image(url),
    }

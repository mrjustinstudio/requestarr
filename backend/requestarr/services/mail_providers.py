"""Mail providers for email alerts. Picking one fills in the server, port
and security, so whoever runs Requestarr only types the sending address and
pastes an app password or key. Every install uses its own account.

Checked against each provider's own help pages, Dec 2026. Outlook.com is
listed only to say it can't be used: Microsoft now wants its own sign-in
(OAuth) for mail apps there, and Requestarr sends with a password or key.
"""

from __future__ import annotations

from .words import keep, tr

# username: "address" = the sending address; a fixed word = that word;
# None = the person types it (shown in the provider's dashboard).
PROVIDERS: list[dict] = [
    {
        "id": "gmail",
        "name": "Gmail",
        "host": "smtp.gmail.com",
        "port": 587,
        "security": "starttls",
        "username": "address",
        "password": keep("App password"),
        "help": keep(
            "Turn on 2-Step Verification in your Google Account, then make an app password and paste it here. Gmail sends up to about 500 emails a day."
        ),
        "link": "https://support.google.com/accounts/answer/185833",
    },
    {
        "id": "outlook",
        "name": keep("Outlook.com or Hotmail"),
        "works": False,
        "help": keep(
            "Outlook.com and Hotmail now want Microsoft's own sign-in for mail apps, which Requestarr doesn't do, so they can't send Requestarr's alerts. Pick another provider or a sending service."
        ),
        "link": "https://support.microsoft.com/en-us/office/pop-imap-and-smtp-settings-for-outlook-com-d088b986-291d-42b8-9564-9c414e2aa040",
    },
    {
        "id": "icloud",
        "name": "iCloud Mail",
        "host": "smtp.mail.me.com",
        "port": 587,
        "security": "starttls",
        "username": "address",
        "password": keep("App-specific password"),
        "help": keep(
            "Turn on two-factor authentication for your Apple Account, then make an app-specific password and paste it here. Send from your iCloud address."
        ),
        "link": "https://support.apple.com/en-us/102654",
    },
    {
        "id": "yahoo",
        "name": "Yahoo Mail",
        "host": "smtp.mail.yahoo.com",
        "port": 465,
        "security": "ssl",
        "username": "address",
        "password": keep("App password"),
        "help": keep(
            "Make an app password in your Yahoo account's security settings and paste it here. Yahoo doesn't offer app passwords on every account."
        ),
        "link": "https://help.yahoo.com/kb/generate-password-sln15241.html",
    },
    {
        "id": "brevo",
        "name": keep("Brevo (sending service)"),
        "host": "smtp-relay.brevo.com",
        "port": 465,
        "security": "ssl",
        "username": None,
        "password": keep("SMTP key"),
        "help": keep(
            "In Brevo, open SMTP & API, then the SMTP tab: copy the login shown there and make an SMTP key (not an API key). Send from a sender you added in Brevo."
        ),
        "link": "https://developers.brevo.com/docs/smtp-integration",
    },
    {
        "id": "sendgrid",
        "name": keep("SendGrid (sending service)"),
        "host": "smtp.sendgrid.net",
        "port": 587,
        "security": "starttls",
        "username": "apikey",
        "password": keep("API key"),
        "help": keep(
            "Make an API key with Mail Send permission and paste it here. Send from a sender you verified in SendGrid."
        ),
        "link": "https://www.twilio.com/docs/sendgrid/for-developers/sending-email/getting-started-smtp",
    },
    {
        "id": "resend",
        "name": keep("Resend (sending service)"),
        "host": "smtp.resend.com",
        "port": 465,
        "security": "ssl",
        "username": "resend",
        "password": keep("API key"),
        "help": keep(
            "Make an API key with sending access and paste it here. Send from an address on a domain you verified in Resend. The free plan sends 100 emails a day."
        ),
        "link": "https://resend.com/docs/send-with-smtp",
    },
    {
        "id": "other",
        "name": keep("Other mail server"),
        "host": None,
        "port": None,
        "security": None,
        "username": None,
        "password": keep("Password"),
        "help": keep(
            "Type the sending (SMTP) server, port and security your mail provider gives. Port 587 usually means STARTTLS and 465 means SSL."
        ),
        "link": None,
    },
]

BY_ID = {p["id"]: p for p in PROVIDERS}


def shown() -> list[dict]:
    """PROVIDERS for Settings, its words in the reader's language. Brand
    names alone stay as they are."""
    return [
        {
            **p,
            "name": tr(p["name"]),
            "help": tr(p["help"]),
            **({"password": tr(p["password"])} if p.get("password") else {}),
        }
        for p in PROVIDERS
    ]


def get(provider_id: str | None) -> dict | None:
    return BY_ID.get(provider_id or "")


def works(p: dict) -> bool:
    return p.get("works", True)

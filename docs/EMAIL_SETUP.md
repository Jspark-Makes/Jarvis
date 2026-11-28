# Gmail and email setup

JARVIS can send mail through Gmail's SMTP service and can read mail through
IMAP. Sending always waits for approval on the JARVIS HUD, which displays the
complete recipient, subject, and message body before anything is sent.

## Gmail

1. Enable 2-Step Verification on the Google account.
2. Create an App Password in Google Account security settings.
3. Put the email address and App Password in the local
   `config/email_config.json` file:

```json
{
  "email": "you@gmail.com",
  "password": "your-google-app-password",
  "smtp_server": "smtp.gmail.com",
  "port": 587,
  "imap_server": "imap.gmail.com",
  "imap_port": 993
}
```

Use the Google App Password, not the normal account password. This file is
ignored by Git. Do not paste credentials into chat or commit them.

You can ask JARVIS to check the email configuration or provide the setup guide.
If only sending is needed, IMAP settings are optional; reading inbox messages
requires IMAP access to be enabled for the account.

## Sending

Ask JARVIS to draft/send an email and provide the recipient, subject, and body.
JARVIS shows the exact message on screen. Press **CONFIRM** to send or **CANCEL**
to leave it unsent. A contact name is accepted when that contact has an email
address saved; otherwise give one complete email address.

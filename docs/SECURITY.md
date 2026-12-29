# Security

How Highway Saathi keeps a fleet's data to that fleet, what the owner has to do, and what is
still not covered. The rules live in `backend/app/auth.py` and are tested in
`backend/tests/test_auth.py`, which calls every address the server has as a stranger.

## Who can do what

| | How they get in | What they can do |
|---|---|---|
| **Owner** | types the fleet key (`FLEET_KEY`) on `/fleet`, stays signed in 7 days | everything |
| **Driver** | types a one-time code from the owner, or opens the owner's link, stays signed in 90 days | see and change **one truck**, and take part in the shared hazard reports |
| **Anyone else** | | open the empty pages and `/healthz`; every call for data is refused |

- A new server address is the owner's only, unless it is added to the driver list on purpose.
- The browser or app holds a random 256-bit token. The database holds only a hash of it, and it
  is never in a web address. There are no cookies, so another website cannot act as you.
- Guessing is limited: 20 wrong keys or codes in ten minutes from one address, then a wait.
- Changing `FLEET_KEY` signs everyone out, phones included.

## Setting it up

### On Render

1. When this version is deployed, Render makes a random `FLEET_KEY` if the service has none:
   Render, the `highway-saathi` service, **Environment**, `FLEET_KEY`, copy it. If the variable is
   there but empty or shorter than 12 characters, the server stays locked: type a long one and
   choose **Save, rebuild and deploy**.
2. Open `/fleet` and sign in with it.
3. **Phones**, choose the truck, **Code for one phone**. The driver types the code on the driver
   screen or opens the link. A code works once and for 24 hours.
4. For judges and testers: **Invite link for 25 people (14 days)**. Anyone with the link can act
   as that truck's driver, so put it only where the judges look, and choose a truck you are not
   filming with. It never gives access to the fleet page.
5. A lost phone: **Phones**, **Disconnect**.

### On your own computer

`http://localhost:8000` on the same computer needs no key while `FLEET_KEY` is empty. As soon as
a phone, another computer or a tunnel should reach it, put a `FLEET_KEY` in `.env` and restart:

```bash
python -c "import secrets; print(secrets.token_urlsafe(24))"
```

Tools read the same variable: `FLEET_KEY=... python tools/smoke_test.py https://<address>`.

### Signing the Android app with a private key (recommended)

The repository contains a **public** test signing key, so anyone could sign a fake "update" with
it. To use a private one, once:

```bash
keytool -genkeypair -keystore saathi.keystore -alias saathi -keyalg RSA -keysize 3072 -validity 10000 -dname "CN=Highway Saathi"
base64 -w0 saathi.keystore      # on a Mac: base64 -i saathi.keystore
```

GitHub, the repository, **Settings**, **Secrets and variables**, **Actions**, **New repository
secret**: `SAATHI_KEYSTORE_BASE64` (the long text) and `SAATHI_KEYSTORE_PASSWORD`. Keep the file
and the password somewhere safe and never in the repository: without them you cannot update the
app. Phones must uninstall the old app once, because the signature changes.

## What protects what

- **On the way**: HTTPS only. The Android app refuses plain `http`. The connection to Neon checks
  the database's certificate.
- **Stored**: face photos, the numbers made from them, fuel photos and chalan photos are encrypted
  with `FACE_PHOTO_KEY`. Render generates it. Without it (a laptop) they are not encrypted. If the
  key is lost, those photos cannot be read again.
- **Uploads**: size limits per address, only real JPEG, PNG or WebP, and at most 16 megapixels,
  checked before the picture is unpacked.
- **Paid and slow work** is limited per person: 10 voice calls in ten minutes, and
  `VOICE_PER_DAY` (300) for the whole server.
- **Hazard reports**: one vote per truck in 12 hours, so one phone cannot vote a warning away.
- **Pages**: a content security policy blocks scripts that are not ours, other sites cannot
  frame the pages, and text typed by drivers is escaped on the map.
- **Logs** hold how many words were spoken, not the words (`LOG_SPEECH=1` for debugging).
- **Phone alerts** through ntfy name only the truck, because ntfy.sh is a public service
  (`OWNER_PUSH_DETAILS=1` for the full text). Use a long random topic.
- **Dependencies** are pinned with hashes in `backend/requirements.lock`, and every test run
  checks them for known holes.

## What it does not do

- It is **not end-to-end encrypted**. The server, and so its hosts Render and Neon, handles
  positions and photos. Voqalize handles the audio of a voice call. If a free language model key
  is set, that company receives the driver's words and gauge photos.
- There is one owner password for one fleet. There are no separate accounts for several managers
  or several companies.
- A voice call that is already running when a phone is disconnected can go on until it ends
  (at most an hour).
- The pages inside the Android app do not carry the content security policy.
- The hazard map is shared: any connected driver can report a hazard, true or not.
- Nobody outside the project has tested it.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `FLEET_KEY` | empty (only this computer) | the owner's password, 12 characters or more |
| `FACE_PHOTO_KEY` | empty (not encrypted) | encrypts photos and face data |
| `VOICE_PER_DAY` | `300` | voice calls a day for the whole server |
| `LOG_SPEECH` | off | `1` writes what drivers say to the log |
| `OWNER_PUSH_DETAILS` | off | `1` puts names and places in phone alerts |
| `DB_TLS_VERIFY` | on for Neon | `0` stops checking the database's certificate |
| `SAATHI_AUTH` | on | `off` is for the test suite only, and ignored on Render |

After changing `backend/requirements.txt`, remake the lock with Python 3.12:
`pip-compile --generate-hashes -o requirements.lock requirements.txt` (in `backend/`).

## Reporting a problem

Tell the owner privately (GitHub, **Security**, **Report a vulnerability**), not in a public issue.

# CivicTrack

CivicTrack is a server-rendered civic issue tracker built with FastAPI, SQLite, SQLAlchemy, Jinja2, Bootstrap 5, and Leaflet. Citizens can report local issues, attach a photo, and follow status updates. Administrators can filter reports and update their status.

## Requirements

- Python 3.10+
- The included `venv` virtual environment

## Run on Windows

From the project directory, install the requirements and start the development server:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload --reload-dir app
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The SQLite database is created as `civictrack.db` on first startup.

## Admin account

The first startup seeds this administrator account:

- Email: `admin@civictrack.com`
- Password: `admin123`

Change the seeded admin credentials before deploying the app. Existing users are not overwritten on later startups.

## Configuration

The root `.env` file holds application settings:

- `SECRET_KEY`: signing key for the JWT session cookie
- `DATABASE_URL`: optional SQLAlchemy database URL (defaults to the local SQLite database)
- `ACCESS_TOKEN_MINUTES`: session lifetime, default `1440`
- `COOKIE_SECURE`: set to `true` when serving over HTTPS
- `ADMIN_EMAIL` / `ADMIN_PASSWORD`: optional seed admin credentials

Map tiles are provided by OpenStreetMap. The browser's geolocation feature requires user permission and a secure context (localhost is allowed).

## Features

- JWT authentication in an HTTP-only, SameSite=Lax cookie; bcrypt password hashes
- Citizen and admin roles, with an automatically seeded administrator
- Validated issue reports, optional image uploads (JPG, PNG, WebP; maximum 5 MB), and map-selected coordinates
- Citizen issue history, admin status and category filters, dashboard counts, and a public issue map
- Responsive Bootstrap 5 interface with server-rendered Jinja2 templates

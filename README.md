# CivicTrack
**Live demo:** https://civictrack-2cox.onrender.com
CivicTrack is a server-rendered civic issue tracker built with FastAPI, SQLite, SQLAlchemy, Jinja2, Bootstrap 5, and Leaflet. Citizens can report local issues, attach a photo, and follow status updates. Gemini classifies reports, prioritizes them, and translates descriptions into English. The app detects nearby duplicate reports and lets citizens upvote them. Administrators can override AI classifications and request recent hotspot and trend insights.

## Requirements

- Python 3.10+
- A Google Gemini API key in `GEMINI_API_KEY` for AI classification, translation, and insights

## Run on Windows

From the project directory, install the requirements and start the development server:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload --reload-dir app
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The SQLite database is created as `civictrack.db` on first startup.

## Admin account

The first startup seeds this administrator account when `ADMIN_EMAIL` and `ADMIN_PASSWORD` are not configured:

- Email: `admin@civictrack.com`
- Password: `admin123`

Change the seeded admin credentials before deploying the app. Existing users are not overwritten on later startups.

## Configuration

The root `.env` file holds application settings:

- `SECRET_KEY`: signing key for the JWT session cookie
- `DATABASE_URL`: optional SQLAlchemy database URL (defaults to the local SQLite database); `postgres://` URLs are converted to `postgresql://`
- `ACCESS_TOKEN_MINUTES`: session lifetime, default `1440`
- `COOKIE_SECURE`: set to `true` when serving over HTTPS
- `ADMIN_EMAIL` / `ADMIN_PASSWORD`: optional seed admin credentials
- `GEMINI_API_KEY`: Google Gemini API key; keep it private and out of source control
- `GEMINI_MODEL`: optional Gemini model override (defaults to `gemini-2.5-flash`)

`python-dotenv` loads these settings from the root `.env` file. Map tiles are provided by OpenStreetMap. The browser's geolocation feature requires user permission and a secure context (localhost is allowed).

If Gemini is unavailable, reports are saved with category `Other` and priority `Normal`; the original description is retained when a translation cannot be produced.

## Features

- JWT authentication in an HTTP-only, SameSite=Lax cookie; bcrypt password hashes
- Citizen and admin roles, with an automatically seeded administrator
- Validated issue reports, optional image uploads (JPG, PNG, WebP; maximum 5 MB), and map-selected coordinates
- Citizen issue history, admin status and category filters, dashboard counts, and a public issue map
- AI category auto-detection or optional citizen-selected category, AI priority assignment, English translations of English/Telugu/Hindi/Tamil descriptions, and admin classification overrides
- Duplicate detection within 100 meters for unresolved issues of the same category, with citizen upvotes
- Admin-generated Gemini summaries of recent report hotspots and trends
- Responsive Bootstrap 5 interface with server-rendered Jinja2 templates

## Run tests

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m pytest
```

## Docker

Build and run from the project directory. `.env` is excluded from the image and only read at runtime:

```powershell
docker build -t civictrack .
docker run --env-file .env -e DATABASE_URL=sqlite:////data/civictrack.db -v civictrack_data:/data -v civictrack_uploads:/app/app/uploads -p 8000:8000 civictrack
```

The database and uploaded-photo volumes persist report data. Set `GEMINI_API_KEY` in `.env`; do not bake credentials into the Docker image.

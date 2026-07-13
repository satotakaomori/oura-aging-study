# Oura Aging-Biomarker Self-Study

Personal / small-cohort research tooling to pull **Oura Ring (API v2)** data
into a local data lake for longitudinal aging-biomarker analysis.

> Personal-use OAuth2 app. Personal Access Tokens were retired in Dec 2025, so
> OAuth2 (authorization-code grant) is required even for one's own data.

## Setup

1. Register an OAuth2 app at <https://developer.ouraring.com/applications>
   - **Redirect URI**: `http://localhost:8765/callback` (must match exactly)
   - **Scopes**: personal, daily, heartrate, sleep, workout, spo2, stress,
     heart_health, session, ring_configuration
   - Website / Privacy Policy URL: this repo's URL and `PRIVACY.md` are fine
2. Install deps: `pip install -r requirements.txt`
3. Export credentials (do **not** hardcode):
   ```bash
   export OURA_CLIENT_ID=xxxxxxxx
   export OURA_CLIENT_SECRET=yyyyyyyy
   ```

## Usage

```bash
# one-time authorization (opens browser, click Allow)
python oura_fetch.py auth

# fetch a date range into data_lake/oura/<participant>/
python oura_fetch.py fetch --start 2026-04-03 --end 2026-07-02 --participant P01
```

## Data layout

```
data_lake/oura/<participant>/
  <endpoint>_<start>_<end>.json   # raw JSON (immutable evidence layer)
  _manifest_<start>_<end>.json    # per-endpoint record counts
```

## Security

- `oura_tokens.json`, `data_lake/`, `.env`, and any ID-mapping file are
  git-ignored. **Never commit tokens or health data.**
- Participants are identified by pseudonymous IDs (P01, P02, ...); the mapping
  to real identities is kept encrypted and separate from this repo.

## License / disclaimer
See `TERMS.md` and `PRIVACY.md`. Provided as-is for research use.

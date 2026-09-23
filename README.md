# Northgate Family Clinic voice agent

A local-first LiveKit voice worker for an inbound clinic appointment line. Same audio pipeline
as the reference ride-booking agent: Deepgram speech-to-text, Gemini or Vertex for the language
model, Deepgram text-to-speech, Silero voice activity detection.

The prompt, transactional state, tools API, schedule and patient records all run on your
machine. LiveKit Cloud is the media and SIP control plane; Deepgram and Gemini or Vertex are
the model providers.

## What is enforced in code

- Appointments are only disclosed or changed after the caller's date of birth matches the
  patient on file (`verify_patient`).
- Only a slot returned by `get_available_slots` in this call can be booked or moved to.
- Booking requires a one-time confirmation token tied to the exact read-back and an explicit yes.
- Cancelling within 24 hours carries a 50 dollar fee that is fetched and disclosed before cancel.
- Accounts on a balance hold cannot book; the agent hands off to a person.
- Clinical questions, results and billing go to `transfer_to_human`, never answered.

## Quick start

Requirements: Docker Desktop, Python 3.11 to 3.13, `uv`, a LiveKit Cloud project, Deepgram
credentials, and either a Gemini API key or Vertex credentials.

```bash
cp .env.example .env.local        # fill in LIVEKIT_*, DEEPGRAM_API_KEY, GEMINI_API_KEY
docker compose up -d --build --wait
curl http://localhost:18091/health
uv sync --locked
uv run python -m livekit.agents download-files
uv run python agent/agent.py console
```

Seeded callers: +14155550101 Dana (has a cleaning next week), +14155550102 Marcus (appointment
tomorrow, so cancelling costs a fee), +14155550104 Owen (balance hold, cannot book). Any other
number is treated as a new patient.

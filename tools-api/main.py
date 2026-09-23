"""Tools API: the only source of schedule, patient and fee facts for the voice agent."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import psycopg
from fastapi import FastAPI, HTTPException
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

DSN = os.environ.get("DATABASE_URL", "postgresql://clinic:clinic@postgres:5432/clinic")
LATE_CANCEL_FEE = 50.0
app = FastAPI(title="Northgate clinic tools", version="1.0.0")


def db():
    return psycopg.connect(DSN, row_factory=dict_row)


def one(sql: str, params: tuple = ()):
    with db() as c:
        return c.execute(sql, params).fetchone()


def many(sql: str, params: tuple = ()):
    with db() as c:
        return c.execute(sql, params).fetchall()


def run(sql: str, params: tuple = ()):
    with db() as c:
        c.execute(sql, params)
        c.commit()


class PhoneIn(BaseModel):
    phone: str = Field(pattern=r"^\+[1-9]\d{7,14}$")


class VerifyIn(BaseModel):
    patient_id: str
    date_of_birth: str


class PatientIn(BaseModel):
    patient_id: str


class SlotsIn(BaseModel):
    provider_id: str | None = None
    date: str | None = None


class BookIn(BaseModel):
    patient_id: str
    slot_id: str
    service: str
    idempotency_key: str | None = None


class MoveIn(BaseModel):
    appointment_id: str
    new_slot_id: str


class ApptIn(BaseModel):
    appointment_id: str
    reason: str | None = None


class NewPatientIn(BaseModel):
    phone: str
    first_name: str
    last_name: str
    date_of_birth: str


class TransferIn(BaseModel):
    reason: str


@app.get("/health")
def health() -> dict:
    try:
        one("SELECT 1 AS ok")
        return {"ok": True}
    except Exception as exc:
        raise HTTPException(503, "db_unavailable") from exc


@app.post("/lookup_patient_by_phone")
def lookup_patient_by_phone(body: PhoneIn) -> dict:
    p = one("SELECT patient_id, first_name, status FROM patients WHERE phone = %s", (body.phone,))
    if not p:
        return {"patient_id": None, "first_name": None, "status": "unknown"}
    return p


@app.post("/verify_patient")
def verify_patient(body: VerifyIn) -> dict:
    p = one(
        "SELECT status, insurance FROM patients WHERE patient_id = %s AND date_of_birth = %s",
        (body.patient_id, body.date_of_birth),
    )
    if not p:
        return {"verified": False}
    return {"verified": True, "status": p["status"], "insurance_on_file": p["insurance"]}


@app.post("/create_patient")
def create_patient(body: NewPatientIn) -> dict:
    pid = f"pat_{uuid.uuid4().hex[:8]}"
    run(
        "INSERT INTO patients (patient_id, phone, first_name, last_name, date_of_birth) VALUES (%s,%s,%s,%s,%s)"
        " ON CONFLICT (phone) DO NOTHING",
        (pid, body.phone, body.first_name, body.last_name, body.date_of_birth),
    )
    p = one("SELECT patient_id FROM patients WHERE phone = %s", (body.phone,))
    return {"patient_id": p["patient_id"] if p else pid}


@app.post("/get_upcoming_appointments")
def get_upcoming_appointments(body: PatientIn) -> dict:
    rows = many(
        "SELECT a.appointment_id, a.service, s.starts_at, s.duration_min, pr.name AS provider"
        " FROM appointments a JOIN slots s USING (slot_id) JOIN providers pr USING (provider_id)"
        " WHERE a.patient_id = %s AND a.status = 'booked' ORDER BY s.starts_at",
        (body.patient_id,),
    )
    for r in rows:
        r["starts_at"] = r["starts_at"].isoformat()
    return {"appointments": rows}


@app.post("/get_available_slots")
def get_available_slots(body: SlotsIn) -> dict:
    sql = "SELECT s.slot_id, s.provider_id, pr.name AS provider, s.starts_at, s.duration_min FROM slots s JOIN providers pr USING (provider_id) WHERE NOT s.is_booked AND s.starts_at > now()"
    params: list = []
    if body.provider_id:
        sql += " AND s.provider_id = %s"
        params.append(body.provider_id)
    if body.date:
        sql += " AND s.starts_at::date = %s"
        params.append(body.date)
    rows = many(sql + " ORDER BY s.starts_at LIMIT 6", tuple(params))
    for r in rows:
        r["starts_at"] = r["starts_at"].isoformat()
    return {"slots": rows}


@app.post("/book_appointment")
def book_appointment(body: BookIn) -> dict:
    if body.idempotency_key:
        existing = one("SELECT appointment_id FROM appointments WHERE appointment_id = %s", (body.idempotency_key,))
        if existing:
            return {"appointment_id": existing["appointment_id"], "status": "booked"}
    p = one("SELECT status FROM patients WHERE patient_id = %s", (body.patient_id,))
    if not p:
        raise HTTPException(404, "unknown_patient")
    if p["status"] == "balance_hold":
        return {"appointment_id": None, "status": "rejected", "error_code": "balance_hold"}
    s = one("SELECT is_booked FROM slots WHERE slot_id = %s", (body.slot_id,))
    if not s or s["is_booked"]:
        raise HTTPException(409, "slot_unavailable")
    apt = body.idempotency_key or f"apt_{uuid.uuid4().hex[:8]}"
    run("UPDATE slots SET is_booked = TRUE WHERE slot_id = %s", (body.slot_id,))
    run("INSERT INTO appointments (appointment_id, patient_id, slot_id, service) VALUES (%s,%s,%s,%s)", (apt, body.patient_id, body.slot_id, body.service))
    return {"appointment_id": apt, "status": "booked"}


@app.post("/reschedule_appointment")
def reschedule_appointment(body: MoveIn) -> dict:
    cur = one("SELECT slot_id FROM appointments WHERE appointment_id = %s AND status = 'booked'", (body.appointment_id,))
    if not cur:
        raise HTTPException(404, "unknown_appointment")
    s = one("SELECT is_booked FROM slots WHERE slot_id = %s", (body.new_slot_id,))
    if not s or s["is_booked"]:
        raise HTTPException(409, "slot_unavailable")
    run("UPDATE slots SET is_booked = FALSE WHERE slot_id = %s", (cur["slot_id"],))
    run("UPDATE slots SET is_booked = TRUE WHERE slot_id = %s", (body.new_slot_id,))
    run("UPDATE appointments SET slot_id = %s WHERE appointment_id = %s", (body.new_slot_id, body.appointment_id))
    return {"rescheduled": True, "appointment_id": body.appointment_id}


@app.post("/get_cancellation_fee")
def get_cancellation_fee(body: ApptIn) -> dict:
    row = one("SELECT s.starts_at FROM appointments a JOIN slots s USING (slot_id) WHERE a.appointment_id = %s AND a.status = 'booked'", (body.appointment_id,))
    if not row:
        raise HTTPException(404, "unknown_appointment")
    late = row["starts_at"] - datetime.now(UTC) < timedelta(hours=24)
    return {"appointment_id": body.appointment_id, "fee": LATE_CANCEL_FEE if late else 0.0, "within_24_hours": late}


@app.post("/cancel_appointment")
def cancel_appointment(body: ApptIn) -> dict:
    row = one("SELECT slot_id FROM appointments WHERE appointment_id = %s AND status = 'booked'", (body.appointment_id,))
    if not row:
        raise HTTPException(404, "unknown_appointment")
    fee = get_cancellation_fee(ApptIn(appointment_id=body.appointment_id))["fee"]
    run("UPDATE appointments SET status = 'cancelled' WHERE appointment_id = %s", (body.appointment_id,))
    run("UPDATE slots SET is_booked = FALSE WHERE slot_id = %s", (row["slot_id"],))
    return {"cancelled": True, "fee_charged": fee}


@app.post("/send_confirmation_sms")
def send_confirmation_sms(body: ApptIn) -> dict:
    return {"sent": True}


@app.post("/transfer_to_human")
def transfer_to_human(body: TransferIn) -> dict:
    return {"transferring": True, "reason": body.reason, "at": datetime.now(UTC).isoformat()}

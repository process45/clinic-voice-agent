DROP TABLE IF EXISTS appointments, slots, insurance_plans, patients, providers CASCADE;

CREATE TABLE providers (
    provider_id   TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    specialty     TEXT NOT NULL
);

CREATE TABLE patients (
    patient_id    TEXT PRIMARY KEY,
    phone         TEXT UNIQUE NOT NULL,
    first_name    TEXT NOT NULL,
    last_name     TEXT NOT NULL,
    date_of_birth DATE NOT NULL,
    insurance     TEXT,
    status        TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive','balance_hold'))
);

CREATE TABLE insurance_plans (
    plan_name     TEXT PRIMARY KEY,
    in_network    BOOLEAN NOT NULL
);

CREATE TABLE slots (
    slot_id       TEXT PRIMARY KEY,
    provider_id   TEXT NOT NULL REFERENCES providers(provider_id),
    starts_at     TIMESTAMPTZ NOT NULL,
    duration_min  INTEGER NOT NULL,
    is_booked     BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE appointments (
    appointment_id TEXT PRIMARY KEY,
    patient_id     TEXT NOT NULL REFERENCES patients(patient_id),
    slot_id        TEXT NOT NULL REFERENCES slots(slot_id),
    service        TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'booked' CHECK (status IN ('booked','cancelled','completed')),
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

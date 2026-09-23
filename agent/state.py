from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass, field
from typing import Any


class GuardError(ValueError):
    """Raised when an appointment change is not safe yet."""


@dataclass
class CallState:
    caller_ani: str
    session_id: str
    patient_id: str | None = None
    first_name: str | None = None
    patient_status: str = "unknown"
    verified: bool = False
    offered_slots: dict[str, dict[str, Any]] = field(default_factory=dict)
    listed_appointments: dict[str, dict[str, Any]] = field(default_factory=dict)
    selected_slot: dict[str, Any] | None = None
    selected_service: str | None = None
    confirmation_token: str | None = None
    confirmation_digest: str | None = None
    last_appointment_id: str | None = None

    def set_identity(self, identity: dict[str, Any]) -> None:
        self.patient_id = identity.get("patient_id")
        self.first_name = identity.get("first_name")
        self.patient_status = identity.get("status") or "unknown"

    def require_verified(self) -> None:
        if not self.verified or not self.patient_id:
            raise GuardError("Verify the caller's date of birth before touching appointments.")

    def ensure_bookable(self) -> None:
        if self.patient_status == "balance_hold":
            raise GuardError("This account has a balance hold and cannot book.")

    def remember_slots(self, slots: list[dict[str, Any]]) -> None:
        for slot in slots:
            self.offered_slots[str(slot["slot_id"])] = slot

    def remember_appointments(self, appointments: list[dict[str, Any]]) -> None:
        for one in appointments:
            self.listed_appointments[str(one["appointment_id"])] = one

    def select_slot(self, slot_id: str, service: str) -> dict[str, Any]:
        self.require_verified()
        self.ensure_bookable()
        slot = self.offered_slots.get(slot_id)
        if not slot:
            raise GuardError("That slot was not offered in this call.")
        self.selected_slot = slot
        self.selected_service = service
        self._clear_confirmation()
        return slot

    def prepare_confirmation(self) -> tuple[str, str]:
        self.require_verified()
        self.ensure_bookable()
        if not self.selected_slot or not self.selected_service:
            raise GuardError("Select a slot and a service before confirming.")
        snapshot = {"slot_id": self.selected_slot["slot_id"], "service": self.selected_service}
        raw = json.dumps(snapshot, sort_keys=True)
        self.confirmation_digest = hashlib.sha256(raw.encode()).hexdigest()
        self.confirmation_token = secrets.token_urlsafe(12)
        summary = (
            f"{self.selected_service} with {self.selected_slot.get('provider')} on "
            f"{self.selected_slot['starts_at']}, {self.selected_slot.get('duration_min')} minutes."
        )
        return self.confirmation_token, summary

    def authorize_booking(self, token: str, caller_explicitly_confirmed: bool) -> dict[str, Any]:
        self.require_verified()
        self.ensure_bookable()
        if not caller_explicitly_confirmed:
            raise GuardError("The caller must give an explicit yes before booking.")
        if not self.confirmation_token or token != self.confirmation_token:
            raise GuardError("The confirmation token does not match the current booking.")
        snapshot = {"slot_id": self.selected_slot["slot_id"], "service": self.selected_service}
        if hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest() != self.confirmation_digest:
            raise GuardError("The booking changed after confirmation; read it back again.")
        self._clear_confirmation()
        return snapshot

    def _clear_confirmation(self) -> None:
        self.confirmation_token = None
        self.confirmation_digest = None

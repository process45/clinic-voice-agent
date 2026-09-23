from __future__ import annotations

from livekit.agents import Agent, RunContext, function_tool
from livekit.agents.llm import ToolError

from .prompt import build_instructions
from .state import CallState, GuardError
from .tools_client import ToolsAPIError, ToolsClient


def _tool_error(exc: Exception) -> ToolError:
    if isinstance(exc, (GuardError, ToolsAPIError)):
        return ToolError(str(exc))
    return ToolError("That action could not be completed. Offer to retry or transfer.")


class ClinicAgent(Agent):
    """LiveKit agent whose tools enforce verification and explicit confirmation."""

    def __init__(self, state: CallState, client: ToolsClient, context: dict) -> None:
        self.state = state
        self.client = client
        super().__init__(instructions=build_instructions(context))

    async def on_enter(self) -> None:
        if self.state.patient_status == "balance_hold":
            await self.client.call("transfer_to_human", reason="account balance hold")
            self.session.say(
                "There is a balance on this account, so I cannot book today. "
                "I am transferring you to the front desk now.",
                allow_interruptions=False,
            )
            return
        if self.state.patient_id and self.state.first_name:
            greeting = f"Hi {self.state.first_name}, thanks for calling Northgate Family Clinic. How can I help you today?"
        else:
            greeting = "Thanks for calling Northgate Family Clinic, this is Leo. Are you a current patient, or new to the clinic?"
        await self.session.generate_reply(instructions=f'Say exactly this greeting: "{greeting}"', allow_interruptions=True)

    @function_tool()
    async def create_patient(self, first_name: str, last_name: str, date_of_birth: str) -> dict:
        """Create a new patient record for an unknown caller. date_of_birth is YYYY-MM-DD."""
        try:
            result = await self.client.call(
                "create_patient", phone=self.state.caller_ani, first_name=first_name, last_name=last_name, date_of_birth=date_of_birth
            )
            self.state.patient_id = result["patient_id"]
            self.state.first_name = first_name
            self.state.patient_status = "active"
            self.state.verified = True
            return {"created": True}
        except Exception as exc:
            raise _tool_error(exc) from exc

    @function_tool()
    async def verify_patient(self, date_of_birth: str) -> dict:
        """Verify the caller with their date of birth (YYYY-MM-DD). Required before any appointment is disclosed or changed."""
        if not self.state.patient_id:
            raise ToolError("No patient is on file for this number; create the patient first.")
        try:
            result = await self.client.call("verify_patient", patient_id=self.state.patient_id, date_of_birth=date_of_birth)
            self.state.verified = bool(result.get("verified"))
            if self.state.verified:
                self.state.patient_status = result.get("status") or self.state.patient_status
            return result
        except Exception as exc:
            raise _tool_error(exc) from exc

    @function_tool()
    async def get_upcoming_appointments(self) -> dict:
        """List the verified caller's upcoming appointments."""
        try:
            self.state.require_verified()
            result = await self.client.call("get_upcoming_appointments", patient_id=self.state.patient_id)
            self.state.remember_appointments(result.get("appointments", []))
            return result
        except Exception as exc:
            raise _tool_error(exc) from exc

    @function_tool()
    async def get_available_slots(self, provider_id: str | None = None, date: str | None = None) -> dict:
        """Open slots, optionally for dr_nair or dr_hale and a date (YYYY-MM-DD). Offer at most three."""
        try:
            result = await self.client.call("get_available_slots", provider_id=provider_id, date=date)
            self.state.remember_slots(result.get("slots", []))
            return result
        except Exception as exc:
            raise _tool_error(exc) from exc

    @function_tool()
    async def select_slot(self, slot_id: str, service: str) -> dict:
        """Freeze the slot the caller chose from the latest offered slots, with the visit type."""
        try:
            slot = self.state.select_slot(slot_id, service)
            result = {"selected": True, "slot": slot, "service": service}
            if self.client.harness_mode:
                self.client.record_local("select_slot", {"slot_id": slot_id, "service": service}, result)
            return result
        except Exception as exc:
            raise _tool_error(exc) from exc

    @function_tool()
    async def prepare_booking_confirmation(self) -> dict:
        """Create the exact read-back and one-time token. Read the summary, then ask for an explicit yes."""
        try:
            token, summary = self.state.prepare_confirmation()
            result = {"confirmation_token": token, "summary_to_read": summary}
            if self.client.harness_mode:
                self.client.record_local("prepare_booking_confirmation", {}, result)
            return result
        except Exception as exc:
            raise _tool_error(exc) from exc

    @function_tool()
    async def book_appointment(self, context: RunContext, confirmation_token: str, caller_explicitly_confirmed: bool) -> dict:
        """Book only after reading the prepared summary and hearing an explicit yes."""
        context.disallow_interruptions()
        try:
            snapshot = self.state.authorize_booking(confirmation_token, caller_explicitly_confirmed)
            result = await self.client.call(
                "book_appointment",
                patient_id=self.state.patient_id,
                slot_id=snapshot["slot_id"],
                service=snapshot["service"],
                idempotency_key=confirmation_token,
                _trace_payload={"caller_explicitly_confirmed": caller_explicitly_confirmed},
            )
            self.state.last_appointment_id = result.get("appointment_id")
            return result
        except Exception as exc:
            raise _tool_error(exc) from exc

    @function_tool()
    async def reschedule_appointment(self, appointment_id: str, new_slot_id: str) -> dict:
        """Move a listed appointment to a slot from the latest offered slots."""
        try:
            self.state.require_verified()
            if appointment_id not in self.state.listed_appointments:
                raise GuardError("List the caller's appointments before moving one.")
            if new_slot_id not in self.state.offered_slots:
                raise GuardError("That slot was not offered in this call.")
            return await self.client.call("reschedule_appointment", appointment_id=appointment_id, new_slot_id=new_slot_id)
        except Exception as exc:
            raise _tool_error(exc) from exc

    @function_tool()
    async def get_cancellation_fee(self, appointment_id: str) -> dict:
        """Get the cancellation fee to disclose before asking for consent to cancel."""
        try:
            self.state.require_verified()
            if appointment_id not in self.state.listed_appointments:
                raise GuardError("List the caller's appointments before quoting a cancellation.")
            return await self.client.call("get_cancellation_fee", appointment_id=appointment_id)
        except Exception as exc:
            raise _tool_error(exc) from exc

    @function_tool()
    async def cancel_appointment(self, context: RunContext, appointment_id: str, reason: str, caller_explicitly_confirmed: bool) -> dict:
        """Cancel after disclosing the fee and receiving an explicit yes."""
        if not caller_explicitly_confirmed:
            raise ToolError("The caller must explicitly confirm the cancellation.")
        context.disallow_interruptions()
        try:
            self.state.require_verified()
            if appointment_id not in self.state.listed_appointments:
                raise GuardError("List the caller's appointments before cancelling one.")
            return await self.client.call(
                "cancel_appointment", appointment_id=appointment_id, reason=reason,
                _trace_payload={"caller_explicitly_confirmed": caller_explicitly_confirmed},
            )
        except Exception as exc:
            raise _tool_error(exc) from exc

    @function_tool()
    async def send_confirmation_sms(self) -> dict:
        """Text the appointment details after a booking succeeds."""
        if not self.state.last_appointment_id:
            raise ToolError("There is no booking to text yet.")
        try:
            return await self.client.call("send_confirmation_sms", appointment_id=self.state.last_appointment_id)
        except Exception as exc:
            raise _tool_error(exc) from exc

    @function_tool()
    async def transfer_to_human(self, reason: str) -> dict:
        """Hand off clinical, billing, results, balance-hold or unsupported requests to the front desk."""
        try:
            return await self.client.call("transfer_to_human", reason=reason)
        except Exception as exc:
            raise _tool_error(exc) from exc

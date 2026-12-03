"""Centralized Daily-Life Capability Registry & Safety Classification Matrix for Dhwani."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class CapabilitySpec:
    """Metadata describing one reusable Dhwani smartphone capability."""

    capability_id: str
    module: str
    description: str
    required_params: tuple[str, ...]
    required_permissions: tuple[str, ...]
    risk_level: str  # LOW | MEDIUM | HIGH
    requires_confirmation: bool
    execution_mechanism: str
    verification_procedure: str
    platform_limitations: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability_id": self.capability_id,
            "module": self.module,
            "description": self.description,
            "required_params": list(self.required_params),
            "required_permissions": list(self.required_permissions),
            "risk_level": self.risk_level,
            "requires_confirmation": self.requires_confirmation,
            "execution_mechanism": self.execution_mechanism,
            "verification_procedure": self.verification_procedure,
            "platform_limitations": self.platform_limitations,
        }


CAPABILITY_REGISTRY: dict[str, CapabilitySpec] = {
    "CALL_CONTACT": CapabilitySpec(
        capability_id="CALL_CONTACT",
        module="A_COMMUNICATION",
        description="Resolve contact (with multi-match disambiguation) and place phone call after confirmation.",
        required_params=("target",),
        required_permissions=("CALL_PHONE", "READ_CONTACTS"),
        risk_level="MEDIUM",
        requires_confirmation=True,
        execution_mechanism="ADB Contacts content provider + tel: ACTION_CALL / Telecom dialer",
        verification_procedure="Check contact disambiguation, read back recipient, verify Dialer/InCallUI foreground.",
        platform_limitations="Cellular/VoLTE voice network required; call audio handled by Android Telecom.",
    ),
    "LOOKUP_CONTACT": CapabilitySpec(
        capability_id="LOOKUP_CONTACT",
        module="A_COMMUNICATION",
        description="Search saved and device contacts using Telugu/English phonetic fuzzy match.",
        required_params=("target",),
        required_permissions=("READ_CONTACTS",),
        risk_level="LOW",
        requires_confirmation=False,
        execution_mechanism="MemoryStore + content://com.android.contacts/data/phones",
        verification_procedure="Return exact matched candidate(s) without dialing.",
        platform_limitations="Limited to contacts accessible under active Android user 0.",
    ),
    "ADD_CONTACT": CapabilitySpec(
        capability_id="ADD_CONTACT",
        module="A_COMMUNICATION",
        description="Save a new contact into Dhwani memory and open Android Contact editor.",
        required_params=("target", "phone"),
        required_permissions=("WRITE_CONTACTS",),
        risk_level="MEDIUM",
        requires_confirmation=True,
        execution_mechanism="MemoryStore.save_contact + android.intent.action.INSERT Contacts intent",
        verification_procedure="Verify stored contact and Contacts app insert screen.",
        platform_limitations="Final cloud/SIM sync save remains user-verified in OEM Contacts app.",
    ),
    "CALL_HISTORY_REDIAL": CapabilitySpec(
        capability_id="CALL_HISTORY_REDIAL",
        module="A_COMMUNICATION",
        description="Inspect recent call log and optionally redial after user confirmation.",
        required_params=(),
        required_permissions=("READ_CALL_LOG",),
        risk_level="LOW",
        requires_confirmation=False,
        execution_mechanism="content://call_log/calls ADB query",
        verification_procedure="Return verified recent call entries; confirmation required before dialing.",
        platform_limitations="Dual-SIM / VoIP logs depend on OEM call log provider.",
    ),
    "CALL_ANSWER_REJECT": CapabilitySpec(
        capability_id="CALL_ANSWER_REJECT",
        module="A_COMMUNICATION",
        description="Answer or reject a ringing incoming phone call.",
        required_params=("action",),
        required_permissions=("ANSWER_PHONE_CALLS",),
        risk_level="MEDIUM",
        requires_confirmation=False,
        execution_mechanism="ADB keyevent KEYCODE_CALL (5) / KEYCODE_ENDCALL (6)",
        verification_procedure="Check foreground Telecom/InCall screen state.",
        platform_limitations="May require active ringing state; VoIP third-party call screens vary by app.",
    ),
    "SEND_WHATSAPP": CapabilitySpec(
        capability_id="SEND_WHATSAPP",
        module="B_WHATSAPP",
        description="Compose and send a WhatsApp message with explicit confirmation and visible status verification.",
        required_params=("target", "message"),
        required_permissions=("READ_CONTACTS", "ACCESSIBILITY_UI"),
        risk_level="MEDIUM",
        requires_confirmation=True,
        execution_mechanism="Scoped WhatsApp send URI + GenericUIEngine Send button tap + re-observe UI",
        verification_procedure="Distinguish drafted vs sent vs delivered ticks from live UI; never log chat text.",
        platform_limitations="No private WhatsApp API; E2E delivery depends on network and recipient online status.",
    ),
    "READ_WHATSAPP_MESSAGES": CapabilitySpec(
        capability_id="READ_WHATSAPP_MESSAGES",
        module="B_WHATSAPP",
        description="Read visible messages on the open WhatsApp conversation screen aloud with OTP redaction.",
        required_params=(),
        required_permissions=("ACCESSIBILITY_UI",),
        risk_level="MEDIUM",
        requires_confirmation=True,
        execution_mechanism="GenericUIEngine.observe_ui on com.whatsapp foreground + sensitive-text filter",
        verification_procedure="Extract only current visible bubbles; redact OTP/PINs; never dump entire inbox.",
        platform_limitations="Cannot decrypt/read background closed chats without opening UI.",
    ),
    "SHARE_FILE_WHATSAPP": CapabilitySpec(
        capability_id="SHARE_FILE_WHATSAPP",
        module="B_WHATSAPP",
        description="Locate a user file and share via Android share sheet / WhatsApp after confirming file and recipient.",
        required_params=("file_query", "target"),
        required_permissions=("READ_MEDIA_IMAGES", "READ_MEDIA_VIDEO", "READ_EXTERNAL_STORAGE"),
        risk_level="MEDIUM",
        requires_confirmation=True,
        execution_mechanism="MediaStore search + My Files / System Share Sheet / WhatsApp UI chooser",
        verification_procedure="Confirm exact file name + recipient before share; observe foreground share transition.",
        platform_limitations="Android FileUriExposedException blocks raw file:// direct share; uses UI/Content URI.",
    ),
    "YOUTUBE_CONTROL": CapabilitySpec(
        capability_id="YOUTUBE_CONTROL",
        module="C_ENTERTAINMENT",
        description="Launch YouTube, search Telugu/English videos, open/play, pause/resume, and control volume.",
        required_params=(),
        required_permissions=("MEDIA_CONTROL",),
        risk_level="LOW",
        requires_confirmation=False,
        execution_mechanism="YouTube SEARCH intent + GenericUIEngine video list selection + dumpsys media_session check",
        verification_procedure="Verify playback status strictly from dumpsys media_session + UI state.",
        platform_limitations="Skippable ads / YouTube Premium offline download restrictions belong to YouTube.",
    ),
    "FIND_AND_OPEN_FILE": CapabilitySpec(
        capability_id="FIND_AND_OPEN_FILE",
        module="D_FILES",
        description="Find photos, PDFs, DOCX, videos or recent downloads via MediaStore and open or read aloud.",
        required_params=("file_query",),
        required_permissions=("READ_EXTERNAL_STORAGE", "READ_MEDIA_*"),
        risk_level="LOW",
        requires_confirmation=False,
        execution_mechanism="content://media/external/file query + scoped /sdcard/Download read-only pull for PDF/DOCX",
        verification_procedure="Return exact matching filenames/sizes; read only user-selected accessible document text.",
        platform_limitations="Cannot read encrypted PDFs, protected app internal storage (/data/data), or locked vaults.",
    ),
    "TRAVEL_ASSISTANCE": CapabilitySpec(
        capability_id="TRAVEL_ASSISTANCE",
        module="E_TRAVEL",
        description="Discover installed train/bus apps (e.g. ixigo, AbhiBus, redBus), assist searches/PNR, and gate bookings.",
        required_params=("travel_kind",),
        required_permissions=("ACCESSIBILITY_UI",),
        risk_level="HIGH",
        requires_confirmation=True,
        execution_mechanism="Dynamic AppInventory resolution + GenericUIEngine guided UI workflow",
        verification_procedure="Strictly distinguish search vs booking-in-progress vs payment-pending vs confirmed PNR.",
        platform_limitations="User retains full control over OTP, CAPTCHA, UPI, and final payment confirmation.",
    ),
    "MAPS_NAVIGATION": CapabilitySpec(
        capability_id="MAPS_NAVIGATION",
        module="F_MAPS",
        description="API-free Google Maps nearby discovery, disambiguation, and verified turn-by-turn handoff.",
        required_params=("destination_query",),
        required_permissions=("ACCESS_FINE_LOCATION",),
        risk_level="LOW",
        requires_confirmation=True,
        execution_mechanism="geo:/google.navigation: Android VIEW intents + MapsNavigator UI + visual extraction",
        verification_procedure="Verify location_mode > 0, disambiguate multiple hits, verify ROUTE_PREVIEW vs ACTIVE_NAVIGATION.",
        platform_limitations="Requires phone GPS enabled; zero Google Maps API keys or external billing.",
    ),
    "GENERAL_QA_AND_TRANSLATION": CapabilitySpec(
        capability_id="GENERAL_QA_AND_TRANSLATION",
        module="G_KNOWLEDGE",
        description="Answer general questions, explain digital forms/services, translate English->Telugu, repeat last reply.",
        required_params=("query",),
        required_permissions=(),
        risk_level="LOW",
        requires_confirmation=False,
        execution_mechanism="ConversationalEngine (Gemini Flash-Lite + honest knowledge limits + turn memory)",
        verification_procedure="Explicitly state uncertainty for live/real-time unverified data.",
        platform_limitations="No live web scraper unless user opens browser/app; explains procedures concisely.",
    ),
    "APP_DISCOVERY_AND_PLAY_STORE": CapabilitySpec(
        capability_id="APP_DISCOVERY_AND_PLAY_STORE",
        module="H_APPS",
        description="Check if an app is installed, launch it, or search official Google Play Store with safety guidance.",
        required_params=("app_name",),
        required_permissions=("QUERY_ALL_PACKAGES",),
        risk_level="MEDIUM",
        requires_confirmation=True,
        execution_mechanism="AppInventoryService + market://search official Play Store URI",
        verification_procedure="Verify package/publisher on Play Store; user confirms Install tap.",
        platform_limitations="Never sideloads APKs or auto-bypasses Play Protect/permissions.",
    ),
    "DEVICE_CONTROLS_AND_ALARMS": CapabilitySpec(
        capability_id="DEVICE_CONTROLS_AND_ALARMS",
        module="I_CONTROLS",
        description="Flashlight, Bluetooth, Wi-Fi guidance, brightness, alarms/reminders, camera, notifications.",
        required_params=(),
        required_permissions=("WRITE_SETTINGS", "SET_ALARM"),
        risk_level="LOW",
        requires_confirmation=False,
        execution_mechanism="Documented ADB svc/settings/intent controls + system Settings sheets for protected toggles",
        verification_procedure="Verify setting/foreground state transition; guide user on protected screens.",
        platform_limitations="Security/location/accessibility permissions are never altered silently.",
    ),
}


def get_capability_matrix() -> list[dict[str, Any]]:
    """Return serializable Daily-Life capability specifications."""
    return [spec.to_dict() for spec in CAPABILITY_REGISTRY.values()]

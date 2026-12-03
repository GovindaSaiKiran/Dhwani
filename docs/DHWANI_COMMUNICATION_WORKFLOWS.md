# DHWANI — Communication Workflows (Modules A & B)

---

## 1. Status Classification

| Workflow | Status | Evidence & Boundaries |
|---|---|---|
| Telugu/English contact search & multi-match disambiguation | Implemented and verified | `MemoryStore.find_matching_contacts()` + `DailyWorkflowCoordinator.resolve_contact_candidates()` tested via `pytest` (`select_contact` multi-turn flow) |
| Phone call initiation (with recipient readback & confirmation) | Implemented and verified in unit/integration tests; guarded on live device | `ADBService.call_contact()` + `pending_confirmation` gate (`CALL_CONTACT` not auto-dialed on real phone without test contact consent) |
| Call history / redial inspection | Implemented and verified on `RZGL52YX8DD` | Live `content://call_log/calls` returned real masked entries (`Shiva ManiDHAR`, `***4242`, `***1563`) |
| Add new contact with confirmation | Implemented, not verified on live device | `DailyWorkflowCoordinator.add_contact_confirmed()` saves to `MemoryStore` + opens `android.intent.action.INSERT` Contacts form |
| Incoming call answer / reject | Implemented, not verified on live ringing call | `DailyWorkflowCoordinator.handle_incoming_call()` (`KEYCODE_CALL` / `KEYCODE_ENDCALL`) |
| Verified WhatsApp compose, confirmation & sent vs drafted check | Implemented and verified in integration tests; guarded against live spam | `DailyWorkflowCoordinator.send_whatsapp_verified()` quotes URI (`shlex.quote`), taps accessibility `Send` button, re-observes chat UI for `drafted` / `sent` / `delivered` ticks |
| Visible WhatsApp message reading aloud | Implemented (on-screen chat only); Blocked for background/bulk inbox | `read_visible_whatsapp_messages()` inspects ONLY currently open WhatsApp screen with OTP/PIN redaction (`sanitize_conversation_text`); WhatsApp has no private Android inbox API |
| Share media/PDF via WhatsApp | Implemented, confirmation-gated; not fired unprompted to external contacts | Uses MediaStore `content://media/external/file/{_id}` URI (`ACTION_SEND -p com.whatsapp`) after recipient & file confirmation |

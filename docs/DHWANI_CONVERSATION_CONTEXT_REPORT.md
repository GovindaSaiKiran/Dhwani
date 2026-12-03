# DHWANI — Conversation Context & Reference Resolution Report

---

## 1. Multi-Turn Slot Filling Across Arbitrary Domains

[`ConversationalEngine`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/conversation_engine.py) pairs [`DialogueStateManager`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/dialogue_state.py) (`PendingTask`) with [`understand_request`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/semantic_understanding.py):
- **Travel Funnel (`SEMANTIC_TRAVEL_PLAN`)**:
  - `"Naaku Palakollu vellali."` → clarifies `"Palakollu కి ట్రైన్ లో వెళ్ళాలనుకుంటున్నారా, బస్సు లోనా, లేక గూగుల్ మ్యాప్స్ దారి చూపించాలా?"` (`missing_information: ["travel_mode_choice"]`)
  - `"Avunu"` → promotes to `railway` domain, notices `origin` missing, asks `"ఎక్కడి నుండి బయలుదేరాలి?"`
  - `"Cherlapally"` → combines `origin="Cherlapally"` + `destination="Palakollu"` + `target_application="Where is my Train"` and launches train workflow cleanly.

---

## 2. Mid-Conversation Entity Corrections & References

- **Corrections (`entity_correction`)**: `"Destination Palakollu kaadu, Vijayawada"` updates `collected_entities["destination"]` in-place while retaining pending `origin`/`travel_mode` slots instead of restarting the task.
- **References (`context_resolution`)**: `"Aa app open cheyyi"`, `"Ade search cheyyi"`, and `"First option"` resolve safely against `ctx.recent_entities` and active `PendingTask`.
- **Ambiguity Guards**: Topic shifts never auto-approve unrelated pending confirmations.

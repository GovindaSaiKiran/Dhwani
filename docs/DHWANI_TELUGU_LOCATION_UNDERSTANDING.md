# DHWANI — Multilingual & Telugu Location Understanding

---

## 1. Design Principle: General Linguistic Structure Over Closed Place Lists

Dhwani does **not** rely on a hardcoded list of destinations or Points of Interest. Instead, [`parse_location_request`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/maps_navigation.py) separates structural Telugu/Tenglish/Hindi/English cues from arbitrary destination names:

1. **Request Categories (`MAPS_REQUEST_KINDS`)**:
   - `nearby_category` (e.g., `"దగ్గరలో ఉన్న ఆసుపత్రి చూపించు"`)
   - `nearby_named` (e.g., `"నాకు దగ్గరలో అపోలో హాస్పిటల్ ఎక్కడ ఉంది"`)
   - `explicit_destination` / `locality_destination` (e.g., `"కొండాపూర్ వెళ్ళడానికి బైక్ రూట్ చూపించు"`, `"సికింద్రాబాద్ రైల్వే స్టేషన్ కి నడిచి ఎలా వెళ్ళాలి"`)
   - `landmark_search` (e.g., `"చార్మినార్ ఎక్కడ ఉంది"`)
   - `directions_to_known` / candidate ordinal pick (`"మొదటిది"`, `"రెండోది"`)
   - `change_travel_mode` (`"నడక దారిలో వెళ్దాం"`, `"బైక్ లో వెళ్దాం"`)
   - `alternate_option`, `navigation_status`, `cancel_navigation`

2. **Travel Mode Detection (`normalize_travel_mode`)**:
   Maps native & Tenglish terms (`కాలినడకన` / `నడిచి` → `walking`, `బైక్` / `టూ వీలర్` → `two_wheeler`, `సైకిల్` → `bicycling`, `బస్సు` / `ట్రైన్` / `మెట్రో` → `transit`, `కారు` / `ఆటో` → `driving`).

3. **Intent & Conversational Preservation**:
   - Bare `"గూగుల్ మ్యాప్స్ తెరువు"` remains `OPEN_APP` (`maps`) in [`dhwani/language.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/language.py) and [`dhwani/intent.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/intent.py).
   - Location queries map to `SEARCH_MAPS_NEARBY`, `SEARCH_MAPS_PLACE`, `START_MAPS_NAVIGATION`, `SELECT_MAPS_CANDIDATE`, `MAPS_CHANGE_MODE`, and `MAPS_NAVIGATION_CONTROL`.
   - Multi-turn context tracking in [`dhwani/conversation_engine.py`](file:///c:/Users/Asus/Downloads/Artemis/dhwani/conversation_engine.py) binds candidate lists (`maps_candidates`) and active destination (`maps_active_destination`) across turns.

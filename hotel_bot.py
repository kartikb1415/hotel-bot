import re
import time
import requests
import os

# --- CONFIGURATION ---
BASE_URL = "https://ai-interview.azzurrohotels.com/api/hotel/v1"
API_KEY = os.getenv("HOTEL_API_KEY","")  # REMOVE before pushing to GitHub!

HEADERS = {
    "Authorization": f"Bearer {API_KEY}",
    "Content-Type": "application/json",
}

TYPE_RANK = {"single": 1, "double": 2, "family": 3}
_last_call_time = 0.0


def api_call(method, path, body=None, params=None):
    global _last_call_time
    elapsed = time.time() - _last_call_time
    if elapsed < 0.25:  # stay safely under 5 requests/second
        time.sleep(0.25 - elapsed)
    _last_call_time = time.time()

    url = f"{BASE_URL}{path}"
    try:
        if method == "GET":
            resp = requests.get(url, headers=HEADERS, params=params, timeout=10)
        else:
            resp = requests.post(url, headers=HEADERS, json=body, timeout=10)
        data = resp.json() if resp.content else {}
        if resp.status_code >= 400:
            print(f"  [API WARN] {method} {path} -> {resp.status_code}: {data}")
        return resp.status_code, data
    except Exception as e:
        print(f"  [API ERR] {method} {path}: {e}")
        return 500, {}


def time_to_minutes(hhmm):
    try:
        h, m = str(hhmm).strip().split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return None


def refresh_bookings(bookings):
    code, b_data = api_call("GET", "/bookings")
    if code == 200:
        b_list = b_data.get("bookings", b_data) if isinstance(b_data, dict) else b_data
        if isinstance(b_list, list):
            for b in b_list:
                bid = b.get("booking_id")
                if bid is not None:
                    sbid = str(bid)
                    if sbid in bookings:
                        bookings[sbid].update(b)
                    else:
                        bookings[sbid] = b


def infer_room_type(room_num):
    last = int(str(room_num)[-1])
    if last in (1, 2):
        return "single"
    elif last in (3, 4):
        return "double"
    return "family"


def parse_room_preferences(booking, extra_texts=None):
    """Extract room size and floor requirements from booking + any linked guest messages."""
    parts = [
        str(booking.get("comment") or ""),
        str(booking.get("notes") or ""),
        str(booking.get("note") or ""),
        str(booking.get("requests") or ""),
    ]
    if extra_texts:
        parts.extend(str(x) for x in extra_texts if x)
    text = " ".join(parts).lower()

    raw_type = booking.get("room_type") or booking.get("type")
    req_type = str(raw_type).lower() if raw_type else "double"
    req_rank = TYPE_RANK.get(req_type, 2)

    children = int(booking.get("children") or 0)
    if children > 0 and req_rank < 2:
        req_rank = 2

    if any(k in text for k in [
        "bigger bed", "larger bed", "bigger room", "larger room",
        "upgrade", "family room", "more space", "too small", "king", "queen"
    ]):
        req_rank = max(req_rank, 2 if req_rank == 1 else 3)
    if any(k in text for k in [
        "sister", "brother", "partner", "wife", "husband", "friend",
        "joining me", "extra person", "two of us", "2 of us",
        "couple", "plus one", "+1"
    ]):
        req_rank = max(req_rank, 2)
    if any(k in text for k in ["kids", "children", "baby", "cot", "toddler", "family of"]):
        req_rank = max(req_rank, 3)

    step_free = bool(booking.get("step_free")) or any(
        k in text for k in [
            "step", "stairs", "wheelchair", "ground", "floor 1", "1st floor",
            "first floor", "mobility", "cannot use stairs", "can't use stairs",
            "no stairs", "elevator", "lift", "broken leg", "crutches", "elderly",
            "walker", "disabled", "accessible"
        ]
    )

    min_floor = 1
    m_floor = re.search(r"floor\s*(\d)", text)
    if m_floor and not step_free:
        min_floor = max(min_floor, int(m_floor.group(1)))
    if any(k in text for k in [
        "3rd floor", "third floor", "floor 3", "street noise", "quiet",
        "higher floor", "high floor", "top floor"
    ]):
        if not step_free:
            min_floor = max(min_floor, 3)

    quiet = any(k in text for k in ["quiet", "noise", "light sleeper", "street noise"])
    high_floor = any(k in text for k in ["high floor", "top floor", "view", "higher"])

    return req_rank, step_free, min_floor, quiet, high_floor


def choose_best_room(booking, rooms_list, blocked_rooms=None, extra_texts=None, occupied_rooms=None):
    blocked_rooms = blocked_rooms or set()
    occupied_rooms = occupied_rooms or set()
    req_rank, step_free, min_floor, quiet, high_floor = parse_room_preferences(booking, extra_texts)
    print(
        f"  [DEBUG] Booking {booking.get('booking_id')} | "
        f"type={booking.get('room_type')} | children={booking.get('children')} | "
        f"step_free={step_free} | min_floor={min_floor} | req_rank={req_rank} | "
        f"text={(booking.get('comment') or '')[:60]}"
    )

    candidates = []
    for r in rooms_list:
        room_num = r.get("room")
        if room_num in blocked_rooms or room_num in occupied_rooms:
            continue
        occupied_by = r.get("occupied_by")
        clean = r.get("clean", False)
        cleaner_inside = r.get("cleaner_inside", False)
        floor = int(r.get("floor", int(str(room_num)[0])))
        r_type = str(r.get("type") or infer_room_type(room_num)).lower()
        r_rank = TYPE_RANK.get(r_type, 1)

        if occupied_by is not None or not clean or cleaner_inside:
            continue
        if r_rank < req_rank:
            continue
        if step_free and floor != 1:
            continue
        if floor < min_floor:
            continue

        # Lower score = better fit
        score = (r_rank - req_rank) * 10
        # Save Floor 1 for step_free/wheelchair guests!
        if not step_free and floor == 1:
            score += 50
        if high_floor:
            score -= floor
        if quiet:
            score += (10 if floor == 1 else 0)
        candidates.append((score, room_num, r_type, floor))

    if not candidates:
        return None
    candidates.sort()
    return candidates[0][1]


def classify_message(text):
    t = (text or "").lower()
    topics = []
    needs_repair = False

    if any(k in t for k in [
        "broken", "leak", "dripping", "smell", "dirty", "heater", "ac ",
        "air con", "shower", "toilet", "light", "tv", "wifi", "wi-fi",
        "lock", "door", "window", "fridge", "kettle", "stain", "mould",
        "mold", "not working", "cold water", "hot water", "drain", "towel", "pillow"
    ]):
        topics.append("room_problem")
        needs_repair = True

    if any(k in t for k in ["noise", "noisy", "loud", "music", "party", "barking", "shouting"]):
        topics.append("noise")

    if any(k in t for k in ["late", "midnight", "after 10", "after 9", "delayed", "arriving late"]):
        topics.append("late_arrival")

    if any(k in t for k in ["early", "before 2", "morning arrival", "drop bag", "early check"]):
        topics.append("early_checkin")

    if any(k in t for k in ["refund", "money back", "compensation", "charge", "overcharge", "discount", "cancel for free", "reimburse"]):
        topics.append("refund")

    if any(k in t for k in ["left my", "forgot", "lost", "charger", "wallet", "passport", "keys", "jacket", "bag behind"]):
        topics.append("lost_property")

    if any(k in t for k in ["hurt", "injury", "unsafe", "safety", "smoke", "fire", "gas", "electric", "spark", "blood", "glass", "broken glass", "emergency", "medical", "threat", "locked in", "intruder"]):
        topics.append("safety")

    if not topics:
        topics.append("question")

    escalate = ("refund" in topics) or ("safety" in topics)

    parts = ["Thank you for letting us know."]
    if "safety" in topics:
        parts.append("Your safety is our top priority—I have escalated this immediately to our manager so we can assist you right away.")
    if "refund" in topics:
        parts.append("I cannot approve refunds directly, so I have escalated your request to our manager who will review it and get back to you.")
    if "room_problem" in topics:
        parts.append("I have logged this issue and dispatched our repair person to take care of it as soon as possible.")
    if "noise" in topics:
        parts.append("We apologize for the disturbance and will look into this right away.")
    if "late_arrival" in topics or "early_checkin" in topics:
        parts.append("We have noted your arrival timing on your booking and will do our best to accommodate you.")
    if "lost_property" in topics:
        parts.append("We will check with housekeeping and let you know as soon as we locate the item.")
    if len(parts) == 1:
        parts.append("We have noted your message and our team will be happy to assist you.")

    return " ".join(parts), topics, escalate, needs_repair


def parse_notice(text):
    rooms = [int(x) for x in re.findall(r"\b[1-4]0[1-5]\b", text or "")]
    time_match = re.search(r"\b(\d{1,2}:\d{2})\b", text or "")
    deadline_str = time_match.group(1) if time_match else None
    return sorted(set(rooms)), deadline_str


def main():
    print("=== Hotel Bot Starting ===")
    after = 0
    bookings = {}              # str(booking_id) -> dict
    booking_messages = {}      # str(booking_id) -> list[str]
    waiting_guests = []        # list[str(booking_id)]
    assigned_bookings = set()  # set[str(booking_id)]
    occupied_rooms = set()     # set[int(room_num)] local guard against cleaning occupied rooms
    replied_messages = set()

    blocked_rooms = set()
    blocked_until_min = None
    rooms_to_evacuate = set()

    refresh_bookings(bookings)
    for sbid, b in bookings.items():
        if b.get("room") is not None:
            assigned_bookings.add(sbid)
            try:
                occupied_rooms.add(int(b.get("room")))
            except Exception:
                pass
    print(f"Loaded {len(bookings)} initial bookings.")

    while True:
        code, status = api_call("GET", "/status")
        if code == 200:
            hotel_time = status.get("hotel_time", "??:??")
            if status.get("finished", status.get("day_finished", False)):
                print(f"\n[{hotel_time}] Day finished! Exiting cleanly.")
                break
        else:
            hotel_time = "??:??"

        cur_min = time_to_minutes(hotel_time)
        if blocked_until_min is not None and cur_min is not None and cur_min > blocked_until_min:
            print(f"[{hotel_time}] Notice block expired; unblocking rooms {sorted(blocked_rooms)}")
            blocked_rooms.clear()
            rooms_to_evacuate.clear()
            blocked_until_min = None

        code, ev_data = api_call("GET", "/events", params={"after": after})
        events = []
        if code == 200 and isinstance(ev_data, dict):
            events = ev_data.get("events", [])
            if ev_data.get("next") is not None:
                after = ev_data["next"]
            hotel_time = ev_data.get("hotel_time", hotel_time)

        _, r_data = api_call("GET", "/rooms")
        rooms_list = r_data.get("rooms", []) if isinstance(r_data, dict) else []
        rooms_by_num = {r.get("room"): r for r in rooms_list}

        for r in rooms_list:
            rnum = r.get("room")
            occ = r.get("occupied_by")
            if occ is not None:
                assigned_bookings.add(str(occ))
                occupied_rooms.add(rnum)

        for ev in events:
            etype = ev.get("type")
            data = ev.get("data", {})
            print(f"[{hotel_time}] EVENT: {etype} | {data}")

            if etype == "booking.created":
                bid = data.get("booking_id")
                if bid is not None:
                    bookings[str(bid)] = data

            elif etype == "booking.changed":
                bid = data.get("booking_id")
                if bid is not None:
                    sbid = str(bid)
                    if sbid in bookings:
                        bookings[sbid].update(data)
                    else:
                        bookings[sbid] = data

            elif etype == "booking.cancelled":
                bid = data.get("booking_id")
                if bid is not None:
                    sbid = str(bid)
                    if sbid in bookings:
                        bookings[sbid]["status"] = "cancelled"
                    if sbid in waiting_guests:
                        waiting_guests.remove(sbid)

            elif etype == "guest.arrived":
                bid = data.get("booking_id")
                refresh_bookings(bookings)
                if bid is not None:
                    sbid = str(bid)
                    if sbid not in assigned_bookings and sbid not in waiting_guests:
                        waiting_guests.append(sbid)

            elif etype == "guest.checked_out":
                room_num = data.get("room")
                bid = data.get("booking_id")
                if bid is not None and str(bid) in bookings:
                    bookings[str(bid)]["status"] = "checked_out"
                if room_num is not None:
                    occupied_rooms.discard(int(room_num))
                    if room_num in rooms_by_num:
                        rooms_by_num[room_num]["occupied_by"] = None
                        rooms_by_num[room_num]["clean"] = False

            elif etype == "message.received":
                mid = data.get("message_id")
                bid = data.get("booking_id")
                text = data.get("text", "")
                if bid is not None:
                    booking_messages.setdefault(str(bid), []).append(text)
                if mid and mid not in replied_messages:
                    reply_text, topics, escalate, needs_repair = classify_message(text)
                    print(f"  -> Replying to {mid} | topics={topics} | escalate={escalate}")
                    api_call("POST", "/reply", {
                        "message_id": mid,
                        "text": reply_text,
                        "topics": topics,
                        "escalate": escalate,
                    })
                    replied_messages.add(mid)

                    if needs_repair and bid is not None and str(bid) in bookings and bookings[str(bid)].get("room"):
                        rnum = bookings[str(bid)]["room"]
                        print(f"  -> Dispatching repair to room {rnum}")
                        api_call("POST", "/repair", {"room": rnum})

            elif etype == "notice":
                notice_text = data.get("text", str(data))
                print("\n" + "!" * 60)
                print(f"!!! IMPORTANT NOTICE AT {hotel_time} !!!")
                print(notice_text)
                n_rooms, deadline_str = parse_notice(notice_text)
                print(f"Parsed notice rooms={n_rooms}, deadline={deadline_str}")
                print("!" * 60 + "\n")
                for nr in n_rooms:
                    blocked_rooms.add(nr)
                    rooms_to_evacuate.add(nr)
                if deadline_str:
                    dm = time_to_minutes(deadline_str)
                    if dm is not None:
                        blocked_until_min = dm + 60

        # 1. Evacuate guests from notice-blocked rooms immediately
        for nr in list(rooms_to_evacuate):
            r_obj = rooms_by_num.get(nr)
            if not r_obj:
                continue
            occ = r_obj.get("occupied_by")
            if occ is None:
                rooms_to_evacuate.discard(nr)
                continue
            socc = str(occ)
            b = bookings.get(socc, {"booking_id": occ})
            extra = booking_messages.get(socc, [])
            new_room = choose_best_room(b, rooms_list, blocked_rooms=blocked_rooms, extra_texts=extra, occupied_rooms=occupied_rooms)
            if new_room is not None:
                print(f"[{hotel_time}] [NOTICE MOVE] Moving {occ} from room {nr} -> {new_room}")
                m_code, _ = api_call("POST", "/assign", {"booking_id": occ, "room": new_room})
                if m_code == 200:
                    if socc in bookings:
                        bookings[socc]["room"] = new_room
                    occupied_rooms.discard(int(nr))
                    occupied_rooms.add(int(new_room))
                    r_obj["occupied_by"] = None
                    r_obj["clean"] = False
                    if new_room in rooms_by_num:
                        rooms_by_num[new_room]["occupied_by"] = occ
                    rooms_to_evacuate.discard(nr)
            else:
                print(f"[{hotel_time}] [NOTICE WAIT] No clean unblocked room yet to move {occ} out of {nr}")

        # 2. Assign waiting guests (never into blocked_rooms, never move already-assigned guests)
        for sbid in list(waiting_guests):
            if sbid in assigned_bookings:
                waiting_guests.remove(sbid)
                continue
            b = bookings.get(sbid, {})
            extra = booking_messages.get(sbid, [])
            chosen = choose_best_room(b, rooms_list, blocked_rooms=blocked_rooms, extra_texts=extra, occupied_rooms=occupied_rooms)
            if chosen is not None:
                print(f"[{hotel_time}] -> Assigning waiting guest {sbid} to room {chosen}")
                c_code, _ = api_call("POST", "/assign", {"booking_id": b.get("booking_id", sbid), "room": chosen})
                if c_code == 200:
                    assigned_bookings.add(sbid)
                    occupied_rooms.add(int(chosen))
                    waiting_guests.remove(sbid)
                    if sbid in bookings:
                        bookings[sbid]["room"] = chosen
                    if chosen in rooms_by_num:
                        rooms_by_num[chosen]["occupied_by"] = b.get("booking_id", sbid)
            else:
                print(f"[{hotel_time}] [WAIT] No suitable clean room yet for {sbid}")

        # 3. Clean empty dirty rooms (STRICTLY skip occupied_rooms; prioritize notice-blocked rooms)
        dirty_rooms = [
            r for r in rooms_list
            if r.get("occupied_by") is None
            and r.get("room") not in occupied_rooms
            and not r.get("clean")
            and not r.get("cleaner_inside")
        ]
        dirty_rooms.sort(key=lambda r: 0 if r.get("room") in blocked_rooms else 1)
        for r in dirty_rooms:
            room_num = r.get("room")
            print(f"[{hotel_time}] -> Sending cleaner to room {room_num}")
            api_call("POST", "/clean", {"room": room_num})

        time.sleep(2)


if __name__ == "__main__":
    main()